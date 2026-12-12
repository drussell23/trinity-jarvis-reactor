"""Who may reach Reactor, and who may change it.

Reactor's HTTP surfaces accept training triggers, model deploys and
rollbacks, scheduler rules, and the experience and correction streams the
next adapter is trained on. Until this module they bound every interface
(``0.0.0.0``), allowed every browser origin WITH credentials, and accepted
every mutation from anyone who could connect. One policy now covers both
servers (``reactor_core.api.server``'s FastAPI app and ``run_reactor``'s
aiohttp app):

* **Bind** -- loopback unless the operator names an interface.
* **CORS** -- no origin is allowed unless the operator lists it. A wildcard
  is refused, because credentials are allowed and ``*`` plus credentials
  is every web page the operator ever opens.
* **Mutation** -- any method that is not safe (RFC 9110 9.2.1) needs a
  credential: ``Authorization: Bearer <REACTOR_CORE_API_KEY>`` (the header
  JARVIS' ``ReactorCoreClient`` already sends), or the root supervisor's
  ``X-Root-Auth`` control-plane HMAC (``managed_mode.verify_hmac_auth``).
  With neither configured, mutations are refused: an unconfigured server
  must not be an open one.

Secrets are compared in constant time and never logged.
"""
from __future__ import annotations

import hmac
import logging
import os
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence

logger = logging.getLogger(__name__)

ENV_API_KEY = "REACTOR_CORE_API_KEY"
ENV_CORS_ORIGINS = "REACTOR_CORE_CORS_ORIGINS"
#: The interface a server binds when the operator names none.
LOOPBACK = "127.0.0.1"
#: RFC 9110 9.2.1. A definition, not a setting.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})

HeaderGetter = Callable[[str], Optional[str]]


def bind_host(*env_names: str) -> str:
    """The first of *env_names* that is set, else :data:`LOOPBACK`."""
    for name in env_names:
        raw = os.environ.get(name, "").strip()
        if raw:
            return raw
    return LOOPBACK


def cors_origins() -> List[str]:
    """Origins from :data:`ENV_CORS_ORIGINS` (comma separated). Empty by
    default; a ``*`` entry is dropped, loudly."""
    out: List[str] = []
    for part in os.environ.get(ENV_CORS_ORIGINS, "").split(","):
        origin = part.strip()
        if not origin:
            continue
        if origin == "*":
            logger.warning("[ControlPlane] %s contains '*'; ignored -- list origins explicitly",
                           ENV_CORS_ORIGINS)
            continue
        out.append(origin)
    return out


@dataclass(frozen=True)
class Decision:
    ok: bool
    status: int = 200
    reason: str = ""


def _api_key() -> str:
    return os.environ.get(ENV_API_KEY, "")


def _bearer_ok(header: Optional[str], key: str) -> bool:
    if not key or not header:
        return False
    scheme, _, token = header.strip().partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return False
    return hmac.compare_digest(token.strip().encode("utf-8"), key.encode("utf-8"))


def _root_auth() -> Optional[Callable[[str], bool]]:
    """The root supervisor's HMAC check, when this process is configured
    for it. ``managed_mode`` lives at the repo root, not in the package, so
    an installed Reactor may lack it; then the path is simply unavailable."""
    try:
        from managed_mode import get_control_plane_secret, get_session_id, verify_hmac_auth
    except ImportError:
        return None
    secret, session = get_control_plane_secret(), get_session_id()
    if not secret or not session:
        return None
    return lambda header: bool(header) and verify_hmac_auth(header, session, secret)


def authorize(method: str, header: HeaderGetter) -> Decision:
    """May this request proceed? NEVER raises: a fault refuses."""
    try:
        if str(method or "").upper() in SAFE_METHODS:
            return Decision(True)
        key, root = _api_key(), _root_auth()
        if not key and root is None:
            return Decision(False, 503, f"mutations disabled: set {ENV_API_KEY}")
        if _bearer_ok(header("Authorization"), key):
            return Decision(True)
        if root is not None and root(header("X-Root-Auth") or ""):
            return Decision(True)
        return Decision(False, 401, "credential missing or invalid")
    except Exception:  # noqa: BLE001
        logger.warning("[ControlPlane] authorization faulted; refusing", exc_info=True)
        return Decision(False, 500, "authorization failed")


def log_refusal(method: str, path: str, decision: Decision, peer: Sequence[str] = ()) -> None:
    logger.warning("[ControlPlane] refused %s %s from %s: %s (%d)", method, path,
                   ",".join(str(p) for p in peer if p) or "?", decision.reason, decision.status)


__all__ = [
    "Decision", "ENV_API_KEY", "ENV_CORS_ORIGINS", "LOOPBACK", "SAFE_METHODS",
    "authorize", "bind_host", "cors_origins", "log_refusal",
]
