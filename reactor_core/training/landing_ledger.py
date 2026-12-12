"""Verify O+V's landing-provenance ledger the way its writer does.

The ledger (``<events>/provenance/landing_labels.jsonl``) is written by JARVIS'
``observability.landing_provenance``. A label it carries is the strongest
signal the corpus has: :func:`grpo_pipeline.apply_landing_label` turns a row
into ``outcome=success, confidence=1.0``. So a label is used here only when
BOTH of the writer's proofs check out, recomputed byte-for-byte:

* the chain link -- ``record_hash == sha256(prev_hash + canonical(projection))``
  and ``prev_hash`` is the last VERIFIED record's hash (genesis first);
* the MAC -- ``HMAC-SHA256(secret, canonical(payload))`` over the WHOLE payload.

## Why the MAC is not optional

The chain link reuses JARVIS' provenance-ledger construction, which hashes
only the projection ``{op_id, origin, origin_class, ingested_ts}``. A landing
label's ``subject_event_id``, ``landed`` and ``surviving`` are NOT in it, so
anyone who can write the file can rewrite those fields and every link still
verifies. The MAC is the only thing that binds the label's content. Without
the operator's secret this process cannot check it, and then NO label is
verified: the alternative is promoting rows on the word of a file the agent's
own runtime can write. JARVIS' reader accepts MAC-less rows when it has no
secret; this reader does not, on purpose.

## Mirrors, not imports

reactor-core cannot import JARVIS, so the three constructions below mirror
the writer's exactly (``roadmap_reader._canonical_serialize_for_signing`` /
``compute_signature``, ``provenance_ledger.compute_provenance_hash`` /
``_PAYLOAD_FIELDS``, ``biometric_audit_ledger.GENESIS_HASH``) and use the same
secret variable. ``tests/training/test_landing_ledger.py`` pins them with
golden values. If the writer's format changes, this file changes with it.

## What the chain can and cannot show

A record that fails either proof is rejected and does not advance the tip --
the writer appends to the tip ITS reader verified, so this is the same walk.
A ledger whose first record does not chain to genesis has lost its head
(every record is then rejected, and that is reported). A truncated TAIL is
indistinguishable from a shorter ledger: a hash chain cannot prove absence.

The writer records no key id, so rotation cannot be verified from the file:
records MAC'd under a retired secret are rejected once the secret changes.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

logger = logging.getLogger(__name__)

#: The variable JARVIS' writer reads its secret from
#: (``roadmap_reader._ENV_HMAC_SECRET``). One secret, one name.
ENV_SECRET = "JARVIS_ROADMAP_READER_HMAC_SECRET"

#: ``biometric_audit_ledger.GENESIS_HASH``.
GENESIS_HASH = "0" * 64

#: ``provenance_ledger._PAYLOAD_FIELDS`` -- what the chain link hashes.
CHAIN_FIELDS = ("op_id", "origin", "origin_class", "ingested_ts")


def secret_from_env() -> Optional[str]:
    """The operator's secret, read fresh. ``None`` when unset."""
    raw = os.environ.get(ENV_SECRET, "")
    return raw or None


def canonical(payload: Mapping[str, Any]) -> bytes:
    """``roadmap_reader._canonical_serialize_for_signing``."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def chain_hash(prev_hash: str, payload: Mapping[str, Any]) -> str:
    """``provenance_ledger.compute_provenance_hash``."""
    projected = {k: payload.get(k) for k in CHAIN_FIELDS}
    h = hashlib.sha256()
    h.update((prev_hash or GENESIS_HASH).encode("utf-8"))
    h.update(json.dumps(projected, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    return h.hexdigest()


def mac(payload: Mapping[str, Any], secret: str) -> str:
    """``roadmap_reader.compute_signature``."""
    return hmac.new(secret.encode("utf-8"), canonical(payload), hashlib.sha256).hexdigest()


def mac_valid(payload: Mapping[str, Any], received: Any, secret: Optional[str]) -> bool:
    """``roadmap_reader.verify_signature``: constant-time, never raises."""
    if not secret or not isinstance(received, str) or not received.strip():
        return False
    try:
        return hmac.compare_digest(mac(payload, secret), received.strip())
    except (TypeError, ValueError):
        return False


@dataclass
class LedgerReport:
    """What a read found. ``labels`` holds VERIFIED labels only."""

    path: str = ""
    labels: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    tip: str = GENESIS_HASH
    records: int = 0
    accepted: int = 0
    rejected_chain: int = 0
    rejected_mac: int = 0
    unreadable: int = 0
    key_available: bool = False
    head_missing: bool = False

    @property
    def rejected(self) -> int:
        return self.rejected_chain + self.rejected_mac + self.unreadable

    def render(self) -> str:
        return (f"path={self.path} records={self.records} accepted={self.accepted} "
                f"rejected_chain={self.rejected_chain} rejected_mac={self.rejected_mac} "
                f"unreadable={self.unreadable} key={'yes' if self.key_available else 'NO'}"
                f"{' head_missing' if self.head_missing else ''}")


def read_verified_labels(path: Path, *, secret: Optional[str] = None,
                         use_env: bool = True) -> LedgerReport:
    """Walk the ledger, keeping ``subject_event_id -> latest verified label``.

    *secret* defaults to :func:`secret_from_env` (``use_env=False`` disables
    that, for callers that pass the key explicitly). An absent ledger is an
    empty report. NEVER raises.
    """
    report = LedgerReport(path=str(path))
    key = secret if secret is not None else (secret_from_env() if use_env else None)
    report.key_available = bool(key)
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return report
    first = True
    for line in lines:
        if not line.strip():
            continue
        report.records += 1
        try:
            rec = json.loads(line)
            payload = rec["payload"]
            if not isinstance(payload, dict):
                raise TypeError("payload is not an object")
            subject = payload["subject_event_id"]
        except (ValueError, KeyError, TypeError):
            report.unreadable += 1
            first = False
            continue
        if first:
            report.head_missing = rec.get("prev_hash") != GENESIS_HASH
            first = False
        try:
            linked = (rec.get("prev_hash") == report.tip
                      and rec.get("record_hash") == chain_hash(report.tip, payload))
        except (TypeError, ValueError):
            linked = False
        if not linked:
            report.rejected_chain += 1
            continue
        if not mac_valid(payload, rec.get("mac"), key):
            report.rejected_mac += 1
            continue
        report.tip = rec["record_hash"]
        report.accepted += 1
        report.labels[str(subject)] = payload
    if report.records and (report.rejected or not report.key_available):
        logger.warning(
            "[LandingLedger] %d of %d landing labels NOT verified (%s)%s",
            report.records - report.accepted, report.records, report.render(),
            "" if report.key_available else
            f" -- {ENV_SECRET} is unset in this process, so no label's MAC can be "
            "checked and none promotes a row",
        )
    return report


__all__ = [
    "CHAIN_FIELDS", "ENV_SECRET", "GENESIS_HASH", "LedgerReport", "canonical",
    "chain_hash", "mac", "mac_valid", "read_verified_labels", "secret_from_env",
]
