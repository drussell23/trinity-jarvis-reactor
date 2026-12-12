"""
portable_fcntl - the one place Reactor asks the OS for an advisory file lock.

Drop-in for the slice of ``fcntl`` Reactor uses (``flock`` + ``LOCK_*``)::

    from reactor_core.utils import portable_fcntl as fcntl

POSIX (macOS, Linux): the real ``fcntl`` objects are re-exported unchanged, so
behaviour there is byte-identical to ``import fcntl``.

Windows: ``flock`` is built on ``msvcrt.locking``. This is the same contract as
JARVIS's ``backend/core/portable_fcntl.py`` -- same lock byte, same environment
knobs -- so a file both repos lock excludes across them too:

* The lock covers one byte at ``JARVIS_PORTABLE_FLOCK_OFFSET`` (default 2**30),
  far past any real content. Windows byte-range locks are MANDATORY, so a lock
  on byte 0 would stop other processes reading the PID/metadata that lock
  files here carry; a range past EOF is legal and blocks only other lockers.
* Contention on a ``LOCK_NB`` request raises ``BlockingIOError`` (errno
  EAGAIN), which every ``except (IOError, OSError)`` around a POSIX ``flock``
  already expects.
* A blocking request polls ``LK_NBLCK`` (``JARVIS_PORTABLE_FLOCK_POLL_S``)
  rather than ``LK_LOCK``, which gives up after ~10 s.
* ``LOCK_SH`` is taken exclusively: ``msvcrt`` has no shared mode. Readers
  serialise; nothing that was safe becomes unsafe.
* As with ``flock``, the OS drops the lock when the handle closes or the
  process dies, so a crash cannot strand it.
"""
from __future__ import annotations

import os
import sys

if sys.platform != "win32":
    from fcntl import LOCK_EX, LOCK_NB, LOCK_SH, LOCK_UN, flock  # noqa: F401  (re-exported)

    IS_EMULATED = False

else:
    import errno as _errno
    import msvcrt as _msvcrt
    import time as _time
    from typing import Any as _Any

    IS_EMULATED = True

    # Values match Linux so code that logs or compares them reads the same.
    LOCK_SH = 1
    LOCK_EX = 2
    LOCK_NB = 4
    LOCK_UN = 8

    def _env_number(name: str, default: float, cast: type) -> _Any:
        try:
            return cast(os.environ.get(name, "") or default)
        except ValueError:
            return cast(default)

    _LOCK_OFFSET = _env_number("JARVIS_PORTABLE_FLOCK_OFFSET", 1 << 30, int)
    _POLL_S = _env_number("JARVIS_PORTABLE_FLOCK_POLL_S", 0.05, float)

    def _fileno(fd: _Any) -> int:
        return fd if isinstance(fd, int) else fd.fileno()

    def _locking(fd: int, mode: int) -> None:
        """Apply ``mode`` to the lock byte, leaving the file position as found."""
        pos = os.lseek(fd, 0, os.SEEK_CUR)
        try:
            os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
            _msvcrt.locking(fd, mode, 1)
        finally:
            os.lseek(fd, pos, os.SEEK_SET)

    def flock(fd: _Any, operation: int) -> None:
        fno = _fileno(fd)
        if operation & LOCK_UN:
            try:
                _locking(fno, _msvcrt.LK_UNLCK)
            except OSError:
                pass  # POSIX unlock of an unheld lock is a no-op too
            return
        if not operation & (LOCK_EX | LOCK_SH):
            raise ValueError(f"unsupported flock operation: {operation!r}")
        while True:
            try:
                _locking(fno, _msvcrt.LK_NBLCK)
                return
            except OSError as exc:
                if exc.errno not in (_errno.EACCES, _errno.EDEADLK, _errno.EAGAIN):
                    raise
                if operation & LOCK_NB:
                    raise BlockingIOError(
                        _errno.EAGAIN, "Resource temporarily unavailable"
                    ) from exc
            _time.sleep(_POLL_S)


__all__ = ["IS_EMULATED", "LOCK_EX", "LOCK_NB", "LOCK_SH", "LOCK_UN", "flock"]
