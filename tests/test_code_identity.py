"""Reactor says what code it runs, so JARVIS's boot can replace a stale one.

JARVIS adopts a Reactor that already answers unless it runs code its checkout
no longer has (trinity_siblings -> daemon_handover). With no identity, that
judgement fell back to the checkout's tracked files, and across a host
boundary it could not be made at all.
"""
from __future__ import annotations

import os
from pathlib import Path

from reactor_core.utils.code_identity import REPO_ROOT, code_identity


def test_the_identity_is_the_protocol_jarvis_reads():
    ident = code_identity()
    assert ident["pid"] == os.getpid() and ident["started_at"]
    assert Path(ident["root"]) == REPO_ROOT == Path(__file__).resolve().parents[1]
    assert "reactor_core/utils/code_identity.py" in ident["sources"]
    assert all(not s.startswith("..") and s.endswith(".py") for s in ident["sources"])
    assert ident["config"] == []          # no file of its own: the launcher's environment configures it


def test_the_server_answers_it_at_identity():
    src = (Path(__file__).resolve().parents[1] / "run_reactor.py").read_text()
    assert 'app.router.add_get("/identity", identity_handler)' in src
    assert '"code": await asyncio.to_thread(code_identity)' in src
