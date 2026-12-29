"""Один снимок разрешённого файла для всех наблюдений за его фрагментами."""
from __future__ import annotations

from hashlib import sha256
import os
from pathlib import Path
from typing import NamedTuple


class FileSnapshot(NamedTuple):
    raw: bytes | None
    sha256: str | None
    error: str | None


def _stamp(info) -> tuple:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def read_snapshot(path: Path | None, limit: int, stats: dict) -> FileSnapshot:
    """Читаем заново даже при неизменном mtime. На ошибке старые байты не годятся."""
    try:
        if path is None or not path.is_file():
            return FileSnapshot(None, None, "file_unavailable")
        before = _stamp(path.stat())
        with path.open("rb") as stream:
            initial = _stamp(os.fstat(stream.fileno()))
            if initial[2] > limit:
                return FileSnapshot(None, None, "file_too_large")
            stats["physical_reads"] += 1
            raw = stream.read(limit + 1)
            # На Windows stat и fstat могут давать разный ctime одного и того же файла.
            if initial != _stamp(os.fstat(stream.fileno())) or before != _stamp(path.stat()) or len(raw) != initial[2]:
                return FileSnapshot(None, None, "file_changed")
    except (OSError, RuntimeError, ValueError):
        return FileSnapshot(None, None, "file_unavailable")
    return FileSnapshot(raw, sha256(raw).hexdigest(), None)
