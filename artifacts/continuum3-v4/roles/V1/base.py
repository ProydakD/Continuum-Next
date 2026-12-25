"""Общие операции V1. Все входы read-only; рабочая папка передаётся явно."""
from pathlib import Path
import hashlib
import json
import sys

assert __debug__, "Запрещено отключать проверки -O"
W, T = map(Path, sys.argv[1:3])
F = W / "final"
V = W / "private/final"
R = W / "review-v1"
OUT = Path(__file__).parent
SIZE = {"I": 128, "II": 26, "III": 24, "IV": 384, "V": 320}


def read(path):
    return json.loads(path.read_bytes())


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      allow_nan=False, separators=(",", ":")).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(value):
    return sha(canonical(value))


def file_sha(path):
    return sha(path.read_bytes())


def save(path, value):
    path.write_bytes(canonical(value) + b"\n")
    print(path.name, file_sha(path), flush=True)


def projects(direction):
    for index in range(SIZE[direction]):
        src = f"{direction}/{index}.json"
        yield read(F / "inputs" / src), read(V / src), F / "trials" / direction / str(index)
