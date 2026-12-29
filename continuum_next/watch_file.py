"""Снимки рабочих файлов для наблюдений за фрагментами и наборами."""
from __future__ import annotations

from fnmatch import fnmatchcase
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
from typing import NamedTuple

from .ledger import canonical

FILESET_ALGORITHM = "continuum.fileset/1"
MAX_ENTRIES = 4096
MAX_FILES = 256
MAX_TOTAL_BYTES = 16 * 1024 * 1024


class FilesetError(ValueError):
    """Код причины для scan без имён файлов и системных сообщений."""


class FileSnapshot(NamedTuple):
    raw: bytes | None
    sha256: str | None
    error: str | None


def _stamp(info) -> tuple:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def read_snapshot(path: Path | None, limit: int, stats: dict, *, expected: tuple | None = None) -> FileSnapshot:
    """Читаем заново даже при неизменном mtime. На ошибке старые байты не годятся."""
    try:
        if path is None or not path.is_file():
            return FileSnapshot(None, None, "file_unavailable")
        before = _stamp(path.stat())
        if expected is not None and before != expected:
            return FileSnapshot(None, None, "file_changed")
        with path.open("rb") as stream:
            initial = _stamp(os.fstat(stream.fileno()))
            # На Windows stat и fstat могут давать разный ctime одного и того же файла.
            if expected is not None and initial[:4] != expected[:4]:
                return FileSnapshot(None, None, "file_changed")
            if initial[2] > limit:
                return FileSnapshot(None, None, "file_too_large")
            stats["physical_reads"] += 1
            raw = stream.read(limit + 1)
            if initial != _stamp(os.fstat(stream.fileno())) or before != _stamp(path.stat()) or len(raw) != initial[2]:
                return FileSnapshot(None, None, "file_changed")
    except (OSError, RuntimeError, ValueError):
        return FileSnapshot(None, None, "file_unavailable")
    return FileSnapshot(raw, sha256(raw).hexdigest(), None)


def validate_pattern(pattern: str) -> None:
    if not re.fullmatch(r"[\w.-]*\*\.[\w-]+(?:\.[\w-]+)*", pattern):
        raise ValueError("fileset requires a filename pattern such as *.sql or test_*.py")


def _members(directory: Path, pattern: str) -> dict[str, tuple]:
    if directory.resolve(strict=True) != directory:
        raise FilesetError("directory_changed")
    members = {}
    total = 0
    with os.scandir(directory) as entries:
        for count, entry in enumerate(entries, 1):
            if count > MAX_ENTRIES:
                raise FilesetError("directory_too_large")
            name = entry.name
            if not fnmatchcase(name, pattern):
                continue
            if name.casefold().startswith(".env") or name.casefold() == ".git":
                raise FilesetError("restricted_member")
            info = (directory / name).lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink > 1
                    or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise FilesetError("unsupported_member")
            total += info.st_size
            if len(members) >= MAX_FILES or total > MAX_TOTAL_BYTES:
                raise FilesetError("fileset_too_large")
            members[name] = _stamp(info)
    return members


def _hashes(directory: Path, members: dict[str, tuple], stats: dict) -> list:
    hashes = []
    for name, expected in sorted(members.items()):
        snapshot = read_snapshot(directory / name, expected[2], stats, expected=expected)
        if snapshot.error:
            raise FilesetError(snapshot.error)
        hashes.append((name, snapshot.sha256))
    return hashes


def measure_fileset(directory: Path, spec: dict, stats: dict) -> dict:
    """Замеряем также пустой набор. Пропуск одного файла обесценил бы весь вывод."""
    members = _members(directory, spec["pattern"])
    hashes = _hashes(directory, members, stats)
    # При копировании с сохранением mtime на Windows могут совпасть все метки.
    if _hashes(directory, members, stats) != hashes:
        raise FilesetError("fileset_changed")
    if _members(directory, spec["pattern"]) != members:
        raise FilesetError("fileset_changed")
    basis = [FILESET_ALGORITHM, spec["path"], spec["pattern"], spec["conditions"], hashes]
    return dict(algorithm=FILESET_ALGORITHM, state="measured", file_count=len(hashes),
                observed={"sha256": sha256(canonical(basis).encode()).hexdigest()})
