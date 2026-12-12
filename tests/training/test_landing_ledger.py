"""Reactor verifies every landing label's chain link AND MAC -- or uses none.

Golden values were computed by JARVIS' own writer primitives
(``roadmap_reader.compute_signature``, ``provenance_ledger.compute_provenance_hash``,
``biometric_audit_ledger.GENESIS_HASH``). If one of these fails, the mirror in
``reactor_core.training.landing_ledger`` has drifted from the writer.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from reactor_core.training import grpo_pipeline as gp
from reactor_core.training import landing_ledger as ll

SECRET = "test-secret"
P1 = {"label_id": "L1", "subject_event_id": "e1", "landed": True, "surviving": True,
      "commit_sha": "abc123", "op_id": "op-1", "candidate_hash": "h", "note": "café"}
P2 = {"label_id": "L2", "subject_event_id": "e2", "landed": True, "surviving": False,
      "op_id": "op-2"}
GOLD = {
    "h1": "14b275d0b0a743e44644aac35a3bc5ad527139f8766017f3d83f24f4898aece9",
    "mac1": "8ffc3a1480f050d9b560478d0afee542e90b7aaa43114b25387e75e1d1862be1",
    "h2": "0a2543e9731d359a6226dcbc1524d0844d297ae0296b092629b3f7329a028fdd",
    "mac2": "36df3a753f6c32a375a42470a1742eb88c6d842bc70e8284a016eba0d40e5e4d",
}


def write_ledger(path: Path, payloads, secret=SECRET) -> list:
    """Records exactly as JARVIS' ``landing_provenance._append`` writes them."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tip, recs = ll.GENESIS_HASH, []
    for p in payloads:
        h = ll.chain_hash(tip, p)
        recs.append({"payload": p, "prev_hash": tip, "record_hash": h,
                     "mac": ll.mac(p, secret) if secret else ""})
        tip = h
    _dump(path, recs)
    return recs


def _dump(path: Path, recs) -> None:
    path.write_text("".join(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n"
                            for r in recs))


@pytest.fixture
def ledger(tmp_path):
    return tmp_path / "provenance" / "landing_labels.jsonl"


def test_mirrors_the_writer_byte_for_byte():
    assert ll.chain_hash(ll.GENESIS_HASH, P1) == GOLD["h1"]
    assert ll.chain_hash(GOLD["h1"], P2) == GOLD["h2"]
    assert ll.mac(P1, SECRET) == GOLD["mac1"]
    assert ll.mac(P2, SECRET) == GOLD["mac2"]


def test_correct_records_are_accepted(ledger):
    write_ledger(ledger, [P1, P2])
    r = ll.read_verified_labels(ledger, secret=SECRET)
    assert set(r.labels) == {"e1", "e2"} and r.accepted == 2 and r.rejected == 0
    assert r.tip == GOLD["h2"]


def test_a_tampered_label_with_a_consistent_chain_is_rejected(ledger):
    """The chain link hashes only op_id/origin/origin_class/ingested_ts, so a
    rewritten ``surviving`` leaves every link valid. Only the MAC catches it."""
    recs = write_ledger(ledger, [P1, P2])
    recs[1]["payload"] = {**P2, "surviving": True}
    assert recs[1]["record_hash"] == ll.chain_hash(recs[0]["record_hash"], recs[1]["payload"])
    _dump(ledger, recs)
    r = ll.read_verified_labels(ledger, secret=SECRET)
    assert set(r.labels) == {"e1"} and r.rejected_mac == 1


def test_a_forged_mac_under_the_wrong_key_is_rejected(ledger):
    write_ledger(ledger, [P1], secret="not-the-operator")
    assert ll.read_verified_labels(ledger, secret=SECRET).labels == {}


def test_no_key_means_nothing_is_verified(ledger, monkeypatch, caplog):
    monkeypatch.delenv(ll.ENV_SECRET, raising=False)
    write_ledger(ledger, [P1, P2])
    r = ll.read_verified_labels(ledger)
    # The first fails its MAC; the tip stays at genesis, so the second no
    # longer links either -- the writer's own walk.
    assert r.labels == {} and not r.key_available and r.rejected == 2
    assert ll.ENV_SECRET in caplog.text and SECRET not in caplog.text


def test_unsigned_records_are_never_verified(ledger):
    """JARVIS writes ``mac=""`` when it has no secret; such a row is unverifiable."""
    write_ledger(ledger, [P1], secret=None)
    assert ll.read_verified_labels(ledger, secret=SECRET).labels == {}


def test_the_key_is_read_from_the_writers_variable(ledger, monkeypatch):
    monkeypatch.setenv(ll.ENV_SECRET, SECRET)
    write_ledger(ledger, [P1])
    assert set(ll.read_verified_labels(ledger).labels) == {"e1"}


def test_a_rejected_record_does_not_advance_the_tip(ledger):
    """Same walk as the writer's reader: the next record chains to the last
    VERIFIED one, so an injected record cannot become a link."""
    recs = write_ledger(ledger, [P1, P2])
    forged = {"payload": {"subject_event_id": "evil", "landed": True, "surviving": True},
              "prev_hash": recs[0]["record_hash"], "mac": "00"}
    forged["record_hash"] = ll.chain_hash(recs[0]["record_hash"], forged["payload"])
    _dump(ledger, [recs[0], forged, recs[1]])
    r = ll.read_verified_labels(ledger, secret=SECRET)
    assert set(r.labels) == {"e1", "e2"} and r.rejected_mac == 1


def test_a_missing_head_is_reported_and_verifies_nothing(ledger):
    recs = write_ledger(ledger, [P1, P2])
    _dump(ledger, recs[1:])
    r = ll.read_verified_labels(ledger, secret=SECRET)
    assert r.head_missing and r.labels == {} and r.rejected_chain == 1


def test_garbage_lines_are_counted_never_fatal(ledger):
    recs = write_ledger(ledger, [P1])
    ledger.write_text("not json\n[1,2]\n" + json.dumps(recs[0]) + "\n{\"payload\": 3}\n")
    r = ll.read_verified_labels(ledger, secret=SECRET)
    assert set(r.labels) == {"e1"} and r.unreadable == 3


def test_absent_ledger_is_empty(tmp_path):
    r = ll.read_verified_labels(tmp_path / "nope.jsonl", secret=SECRET)
    assert r.labels == {} and r.records == 0


def test_the_corpus_reader_promotes_only_verified_labels(tmp_path, monkeypatch):
    events = tmp_path / "events"
    events.mkdir()
    row = {"event_id": "e1", "event_type": "interaction", "user_input": "p",
           "assistant_output": "def test_x():\n    assert 1\n", "outcome": "unknown",
           "confidence": 0.5, "metadata": {"op_id": "op-1", "candidate_hash": "e1",
                                            "should_train": False, "draw_kind": "primary"}}
    (events / "experience_20261007.jsonl").write_text(json.dumps(row) + "\n")
    write_ledger(events / "provenance" / "landing_labels.jsonl", [P1])
    monkeypatch.delenv(ll.ENV_SECRET, raising=False)
    assert list(gp.iter_trajectory_rows(events)) == []
    monkeypatch.setenv(ll.ENV_SECRET, SECRET)
    (out,) = list(gp.iter_trajectory_rows(events))
    assert out["outcome"] == "success" and out["confidence"] == 1.0
