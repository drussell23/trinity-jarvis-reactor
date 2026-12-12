"""What code this Reactor process is running -- so a launcher can tell.

JARVIS's boot adopts a Reactor that already answers instead of starting
another -- unless it runs code its checkout no longer has: then it is handed
over (drained, stopped, started again). Without an identity, that judgement
fell back to the checkout's TRACKED files and could not be made at all across
a host boundary (WSL / Windows), where a listener's pid names nothing.

``GET /identity`` therefore carries the protocol JARVIS reads
(``backend/core/daemon_handover.code_identity``; J-Prime's
``engine/code_identity``): the checkout it runs from, its pid, when its
process started, the checkout's Python sources it loaded, and the
configuration files it applied (``config``). Reactor applies none of its own
-- its settings arrive in the environment its launcher gives it -- so
``config`` is empty, said rather than guessed.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

#: The checkout this package runs from (reactor_core/utils/ -> repo root).
REPO_ROOT = Path(__file__).resolve().parents[2]


def _process_started_at() -> Optional[float]:
    try:
        import psutil
        return float(psutil.Process(os.getpid()).create_time())
    except Exception:  # noqa: BLE001 -- psutil absent: the launcher asks the OS itself
        return None


def loaded_sources(root: Path = REPO_ROOT) -> List[str]:
    """Repo-relative paths of the checkout's Python sources this process loaded."""
    seen = set()
    for module in list(sys.modules.values()):
        path = getattr(module, "__file__", None)
        if not path or not path.endswith(".py"):
            continue
        try:
            seen.add(Path(path).resolve().relative_to(root).as_posix())
        except (ValueError, OSError):
            continue
    return sorted(seen)


def code_identity(root: Path = REPO_ROOT) -> Dict[str, Any]:
    return {
        "root": str(root),
        "pid": os.getpid(),
        "started_at": _process_started_at(),
        "sources": loaded_sources(root),
        "config": [],          # no configuration file of its own: settings come from the launcher's environment
    }


__all__ = ["REPO_ROOT", "code_identity", "loaded_sources"]
