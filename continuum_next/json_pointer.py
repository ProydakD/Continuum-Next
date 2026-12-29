"""Контроль одного скалярного значения JSON по адресу RFC 6901."""
from __future__ import annotations

from hashlib import sha256
import json
import re

from .ledger import canonical, unique_fields
from .watch_file import FileSnapshot

ALGORITHM = "continuum.json-pointer/1"
MAX_BYTES = 1024 * 1024


def validate_pointer(pointer: str) -> str:
    # Пустой указатель обозначает корень. Пробелы в ключах значимы.
    if not isinstance(pointer, str) or len(pointer) > 500 or (pointer and not pointer.startswith("/")):
        raise ValueError("expected a JSON Pointer of at most 500 characters")
    if re.search(r"~(?![01])|[\ud800-\udfff]", pointer):
        raise ValueError("invalid JSON Pointer escape or character")
    return pointer


def _number(token: str) -> tuple[str, str]:
    # Число сохраняем с точной записью, отличимой от строки. Массивы как результат исключены.
    return "number", token


def _reject_constant(token: str) -> None:
    raise ValueError("non-JSON number")


def _value_digest(document, pointer: str) -> tuple[str | None, str | None]:
    node = document
    containers = []
    for token in pointer.split("/")[1:]:
        key = token.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and key in node:
            containers.append("object")
            node = node[key]
        elif isinstance(node, list) and re.fullmatch(r"0|[1-9][0-9]*", key):
            index = int(key)
            if index >= len(node):
                return None, "pointer_missing"
            containers.append("array")
            node = node[index]
        else:
            return None, "pointer_missing"
    if isinstance(node, (dict, list)):
        return None, "expected_scalar"
    try:
        encoded = canonical([containers, node]).encode()
    except UnicodeEncodeError:
        return None, "invalid_text"
    return sha256(encoded).hexdigest(), None


def snapshot(source: FileSnapshot, pointers: frozenset[str], cache: dict, stats: dict) -> tuple[dict, str | None]:
    """Разбираем снимок один раз. В кэше остаются только результаты измерений."""
    if source.raw is None or len(source.raw) > MAX_BYTES:
        return {}, source.error or "file_too_large"
    key = ALGORITHM, source.sha256, pointers
    if key in cache:
        stats["cache_hits"] += 1
        return cache[key], None
    stats["parses"] += 1
    try:
        document = json.loads(source.raw.decode("utf-8-sig"), object_pairs_hook=unique_fields,
                              parse_constant=_reject_constant, parse_int=_number, parse_float=_number)
    except (ValueError, RecursionError):
        return {}, "invalid_json"
    results = {pointer: _value_digest(document, pointer) for pointer in pointers}
    if len(cache) >= 64:
        cache.pop(next(iter(cache)))
    cache[key] = results
    return results, None


def measure(snapshot: tuple[dict, str | None], spec: dict) -> dict:
    values, error = snapshot
    pointer = spec["pointer"]
    digest, reason = values.get(pointer, (None, error))
    if digest is None:
        return dict(algorithm=ALGORITHM, state="unavailable", reason=reason)
    basis = [ALGORITHM, spec["path"], pointer, spec["conditions"], digest]
    observed = {"sha256": sha256(canonical(basis).encode()).hexdigest()}
    return dict(algorithm=ALGORITHM, state="measured", observed=observed)
