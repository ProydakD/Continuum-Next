"""Канонический JSONL: цепочка по trial, без зависимости от порядка строк."""

import hashlib
from importlib import import_module
import json
from pathlib import Path


SCHEMA = "continuum.transfer/5"


def sibling(name):
    return import_module(__package__.rpartition(".")[0] + "." + name if "." in __package__ else name)


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def write(path: Path, value):
    with path.open("xb") as stream:
        stream.write(encode(value) + b"\n")


def read(path: Path):
    return json.loads(path.read_bytes())


def rows(path):
    with path.open("rb") as stream:
        for line in stream:
            yield json.loads(line)


def unique(index, key, value):
    require(key not in index, f"duplicate: {key}")
    index[key] = value


def store(path, records):
    stamps = {}
    with path.open("xb") as stream:
        for record in records:
            unique(stamps, record["trial"], digest(record))
            stream.write(encode(record) + b"\n")
    require(stamps, "empty stream")
    stamp = dict(sha256=digest(stamps), cases=len(stamps))
    write(path.with_suffix(".lock"), stamp)
    return stamp


class Index:
    """По одному смещению и отпечатку на задачу вместо всех деревьев в RAM."""

    def __init__(self, path):
        self.path = path
        self.keys = {}
        self.stamps = {}
        with path.open("rb") as stream:
            while line := stream.readline():
                record = json.loads(line)
                trial = record["trial"]
                unique(self.keys, trial, stream.tell() - len(line))
                self.stamps[trial] = digest(record)
        self.lock = read(path.with_suffix(".lock"))
        require(self.lock == dict(sha256=digest(self.stamps), cases=len(self.keys)),
                path.name + ": broken seal")

    def __enter__(self):
        self.stream = self.path.open("rb")
        return self

    def __exit__(self, *exc):
        self.stream.close()

    def __getitem__(self, trial):
        self.stream.seek(self.keys[trial])
        record = json.loads(self.stream.readline())
        require(digest(record) == self.stamps[trial], "file changed during processing")
        return record

    def match(self, *others):
        for other in others:
            require(self.keys.keys() == other.keys.keys(), "assignment mismatch")
