"""Каноническая запись неизменяемых синтетических свидетельств."""
from __future__ import annotations

import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CORE = "7d350a747dd7dad87a009a41e1d070c2c153276633d77c822ad78e8d77b5bff4"
SCHEMA = "continuum.transfer/3"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def wire(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(wire(value).encode()).hexdigest()


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (wire(value) + "\n").encode()
    if path.suffix == ".gz":
        raw = gzip.compress(raw, compresslevel=5, mtime=0)
    with NamedTemporaryFile(dir=path.parent, delete=False) as fp:
        fp.write(raw)
        fp.flush()
        os.fsync(fp.fileno())
    try:
        os.link(fp.name, path)
    finally:
        Path(fp.name).unlink()


def load(path):
    path = Path(path)
    raw = path.read_bytes()
    if path.suffix == ".gz":
        raw = gzip.decompress(raw)
    value = json.loads(raw)
    require((wire(value) + "\n").encode() == raw, f"non-canonical record: {path.name}")
    return value


def versions():
    from continuum_next import __version__
    files = {path.name: file_hash(path) for path in (ROOT / "continuum_next").glob("*.py")}
    require(__version__ == "2.3.1" and digest(files) == CORE, "stable package drift")
    return dict(schema=SCHEMA, core=__version__, core_hash=CORE,
                files={path.relative_to(HERE).as_posix(): file_hash(path)
                       for path in sorted(HERE.rglob("*.py")) if not path.name.startswith("test_")},
                contract=file_hash(HERE / "CONTRACT.md"))
