"""Контроль значения по точной последовательности ключей TOML."""
from __future__ import annotations

from hashlib import sha256
import re
import tomllib

from .ledger import canonical
from .privacy import contains_secret
from .watch_file import FileSnapshot

ALGORITHM = "continuum.toml-key/1"
MAX_BYTES = 1024 * 1024


def validate_key(key: list[str]) -> list[str]:
    # Точка, пробелы и даже пустая строка допустимы внутри кавычек в TOML.
    if not isinstance(key, list) or not key or not all(isinstance(part, str) for part in key):
        raise ValueError("expected a nonempty array of TOML key names")
    if len(".".join(key)) > 500 or any(re.search(r"[\ud800-\udfff]", part) for part in key):
        raise ValueError("invalid or oversized TOML key")
    if any(contains_secret(part) for part in key):
        raise ValueError("sensitive watch parameter")
    return key.copy()


def _supported(value: object) -> bool:
    if type(value) is int:
        return -(2**63) <= value < 2**63
    if isinstance(value, list):
        return all(isinstance(item, str) for item in value)
    return isinstance(value, (str, bool))


def _value_digest(document: dict, key: tuple[str, ...]) -> tuple[str | None, str | None]:
    value = document
    for part in key:
        if not isinstance(value, dict) or part not in value:
            return None, "key_missing"
        value = value[part]
    # Каноническая запись различает true, 1, "1" и ["1"]. Порядок списка значим.
    if not _supported(value):
        return None, "unsupported_value"
    return sha256(canonical(value).encode()).hexdigest(), None


def snapshot(source: FileSnapshot, keys: frozenset[tuple[str, ...]], cache: dict,
             stats: dict) -> tuple[dict, str | None]:
    if source.raw is None or len(source.raw) > MAX_BYTES:
        return {}, source.error or "file_too_large"
    cache_key = ALGORITHM, source.sha256, keys
    if cache_key in cache:
        stats["cache_hits"] += 1
        return cache[cache_key], None
    stats["parses"] += 1
    try:
        document = tomllib.loads(source.raw.decode("utf-8"))
    except (ValueError, RecursionError, OverflowError):
        return {}, "invalid_toml"
    values = {key: _value_digest(document, key) for key in keys}
    if len(cache) >= 64:
        cache.pop(next(iter(cache)))
    cache[cache_key] = values
    return values, None


def measure(snapshot: tuple[dict, str | None], spec: dict) -> dict:
    values, error = snapshot
    key = tuple(spec["key"])
    digest, reason = values.get(key, (None, error))
    if digest is None:
        return dict(algorithm=ALGORITHM, state="unavailable", reason=reason)
    basis = [ALGORITHM, spec["path"], key, spec["conditions"], digest]
    observed = {"sha256": sha256(canonical(basis).encode()).hexdigest()}
    return dict(algorithm=ALGORITHM, state="measured", observed=observed)
