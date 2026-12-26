"""Общий формат входов и наблюдений самодостаточного примера."""

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path


PACKAGE = Path(__file__).resolve().parent
ROOT = PACKAGE.parents[2]
MODULE = "experiments.continuum3_v6.journey"
PROJECT = "local-fee-switch"
PRICES = {"inspect": 1, "measure": 3, "apply": 1, "tests": 2, "stop": 0}
ARMS = {
    "live": ("FULL", "all"),
    "full": ("FULL", "all"),
    "sql": ("SQL", "all"),
    "empty": ("FULL", "empty"),
    "note": ("FULL", "note"),
    "equal_full": ("FULL", "equal"),
    "equal_sql": ("SQL", "equal"),
    "long_full": ("FULL", "long"),
    "long_sql": ("SQL", "long"),
    "rule": ("FULL", "rule"),
    "adviser": ("FULL", "adviser"),
}


def environment():
    return {k: os.environ[k] for k in ("PATH", "SystemRoot", "TEMP", "TMP", "WINDIR")
            if k in os.environ}


def utc():
    return datetime.now(timezone.utc).isoformat()


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode()


def sha(content):
    return hashlib.sha256(content).hexdigest()


def dump(path, value):
    path.write_bytes(encode(value) + b"\n")


def append(path, value):
    with path.open("ab") as stream:
        stream.write(encode(value) + b"\n")


def lines(path):
    return [json.loads(row) for row in path.read_bytes().splitlines()]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def put(event_id, key, source, version, payload, scope="fees"):
    return {"op": "put", "id": event_id, "scope": scope, "key": key, "version": version,
            "conditions": "local", "source": source, "source_version": version, "payload": payload}


def noise():
    # В другой области совпадают термин, источник и версия, но не адреса.
    return [put(f"n{i}", "deployment", "openapi", "v2",
                {"paths": {"north": f"/catalog/{i}/fee", "south": "/catalog/v1/fee"}},
                scope="catalog") for i in range(1024)]
