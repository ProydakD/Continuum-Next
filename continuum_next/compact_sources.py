"""Общие адреса в context-table/2. Байты кодека v1 закреплены протоколом compact-01."""
from __future__ import annotations

from collections import Counter

from . import compact
from .ledger import canonical

SHARED = "continuum.context-table/2"


def _pack(card: dict, indices: dict[str, int]) -> dict:
    # _pack создаёт новые строки таблицы. Цель, ID и версии остаются у своего наблюдения.
    packed = compact._pack(card)
    evidence = packed["evidence"]
    if "source" in evidence["columns"]:
        column = evidence["columns"].index("source")
        for row in evidence["rows"]:
            source = row[column]
            row[column] = indices.get(source, source)
    return packed


def compact_context(context: dict, *, share_sources: bool = False) -> dict:
    """Выбрать меньший JSON по байтам UTF-8. Для общей таблицы адресов нужен явный запрос."""
    if type(share_sources) is not bool:
        raise ValueError("share_sources must be boolean")
    best = compact.compact_context(context)
    if not share_sources:
        return best
    cards = context["matches"]
    counts = Counter(obs["source"] for card in cards for claim in card["claims"]
                     for obs in claim["evidence"] if "source" in obs)
    sources = [label for label, count in counts.items() if count > 1]
    if not sources:
        return best
    indices = {label: index for index, label in enumerate(sources)}
    shared = {**context, "schema": SHARED, "sources": sources,
              "matches": [_pack(card, indices) for card in cards]}
    return min((best, shared), key=lambda packet: len(canonical(packet).encode()))


def expand_context(context: dict) -> dict:
    """Восстановить обычную карточку из любой версии таблицы своего сервера."""
    if context.get("schema") != SHARED:
        return compact.expand_context(context)
    table = {**context, "schema": compact.TABLE}
    sources = table.pop("sources", None)
    if not isinstance(sources, list) or not all(isinstance(s, str) for s in sources):
        raise ValueError("invalid source table")
    result = compact.expand_context(table)
    for card in result["matches"]:
        for claim in card["claims"]:
            for obs in claim["evidence"]:
                if "source" not in obs or isinstance(obs["source"], str):
                    continue
                index = obs["source"]
                if type(index) is not int or not 0 <= index < len(sources):
                    raise ValueError("invalid source reference")
                obs["source"] = sources[index]
    return result
