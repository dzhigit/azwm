"""Durable directory creation helpers for POSIX-backed AZVM stores."""
from __future__ import annotations

import os
from pathlib import Path


def fsync_directory(path: str | Path) -> None:
    """Persist directory-entry changes on filesystems supporting directory fsync."""
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    fd = os.open(Path(path), flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def ensure_directory_durable(path: str | Path) -> None:
    """Create missing directory components and fsync each parent entry.

    AZVM's production container runs on Linux. A failure is propagated rather
    than silently claiming that a newly created persistence path is durable.
    """
    target = Path(path)
    missing: list[Path] = []
    cursor = target
    while not cursor.exists():
        missing.append(cursor)
        parent = cursor.parent
        if parent == cursor:
            raise FileNotFoundError(str(target))
        cursor = parent

    if not cursor.is_dir():
        raise NotADirectoryError(str(cursor))

    for directory in reversed(missing):
        try:
            directory.mkdir()
        except FileExistsError:
            if not directory.is_dir():
                raise
        fsync_directory(directory.parent)
