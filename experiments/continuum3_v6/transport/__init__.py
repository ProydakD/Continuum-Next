"""Transfer6. Только локальные пакеты: импорт не открывает БД или транспорт."""

import hashlib
import json


def encode(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      allow_nan=False, separators=(",", ":")).encode("utf-8")


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def digest(value: object) -> str:
    return sha256(encode(value))
