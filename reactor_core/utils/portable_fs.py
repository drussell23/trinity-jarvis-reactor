"""portable_fs - filesystem operations whose POSIX form Windows refuses.

``point_link(link, target)`` makes *link* name *target*'s bytes:

* a relative symlink where the OS allows one (macOS, Linux; Windows with
  Developer Mode or elevation) -- byte-identical to ``link.symlink_to(name)``;
* otherwise a hard link (Windows without the symlink privilege, WinError
  1314): the same file under a second name, same volume, no copy, no
  privilege needed on NTFS;
* otherwise a copy (a different volume, or a filesystem with neither).

Re-pointing removes whatever *link* was first, so a later model replaces the
earlier one by the same name in every mode.
"""
from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)


def point_link(link: Path, target: Path) -> str:
    """Point *link* at *target* (a sibling file). Returns the mode used:
    ``"symlink"``, ``"hardlink"`` or ``"copy"``. Raises only if all fail."""
    link, target = Path(link), Path(target)
    if link.exists() or link.is_symlink():
        link.unlink()
    try:
        link.symlink_to(target.name if target.parent == link.parent else target)
        return "symlink"
    except OSError as exc:
        logger.debug("symlink %s -> %s refused (%s); trying a hard link", link, target, exc)
    try:
        os.link(target, link)
        return "hardlink"
    except OSError as exc:
        logger.debug("hard link %s -> %s refused (%s); copying", link, target, exc)
    shutil.copy2(target, link)
    return "copy"


__all__ = ["point_link"]
