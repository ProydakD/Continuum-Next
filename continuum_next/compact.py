"""Табличный транспорт уже отобранного контекста. Не меняет решение об отборе."""
from __future__ import annotations

from collections import Counter

from .ledger import canonical


NATIVE = "continuum.context/1"
TABLE = "continuum.context-table/1"
SHARED = "continuum.context-table/2"


def _table(rows: list[dict], first: tuple[str, ...]) -> dict:
    keys = {key for row in rows for key in row}
    columns = [k for k in first if k in keys] + sorted(keys.difference(first))
    return {"columns": columns, "rows": [[row.get(key) for key in columns] for row in rows]}


def _rows(table: dict) -> list[dict]:
    # В проекциях claims и evidence отсутствующие необязательные поля не сериализованы.
    return [{k: v for k, v in zip(table["columns"], row, strict=True) if v is not None}
            for row in table["rows"]]


def _pack(card: dict, indices: dict[str, int] | None = None) -> dict:
    claims, observations, checks = [], [], {}
    for row in card["claims"]:
        claim = dict(row)
        for obs in claim.pop("evidence"):
            item = {"claim": row["id"], **obs}
            if indices and item.get("source") in indices:
                item["source"] = indices[item["source"]]
            check = item.pop("verification", None)
            if check:
                checks[check["number"]] = check
                item["check_no"] = check["number"]
            observations.append(item)
        claims.append(claim)
    return {**card, "claims": _table(claims, ("id", "usable", "state", "requires", "text")),
            "evidence": _table(observations, ("id", "claim", "active", "stance", "source", "text")),
            "checks": list(checks.values())}


def _unpack(card: dict, sources: list[str]) -> dict:
    result = dict(card)
    claims = _rows(result["claims"])
    by_id = {c["id"]: c for c in claims}
    checks = {c["number"]: c for c in result.pop("checks")}
    for claim in claims:
        claim["evidence"] = []
    for obs in _rows(result.pop("evidence")):
        if "source" in obs and not isinstance(obs["source"], str):
            index = obs["source"]
            if type(index) is not int or not 0 <= index < len(sources):
                raise ValueError("invalid source reference")
            obs["source"] = sources[index]
        if "check_no" in obs:
            obs["verification"] = checks[obs.pop("check_no")]
        by_id[obs.pop("claim")]["evidence"].append(obs)
    return {**result, "claims": claims}


def compact_context(context: dict, *, share_sources: bool = False) -> dict:
    """Выбрать меньший JSON по байтам UTF-8. Для общей таблицы адресов нужен явный запрос."""
    if context.get("schema") != NATIVE:
        raise ValueError("compact_context requires a context/1 result")
    if type(share_sources) is not bool:
        raise ValueError("share_sources must be boolean")
    cards = context["matches"]
    options = [context, {**context, "schema": TABLE, "matches": [_pack(card) for card in cards]}]
    if share_sources:
        # Общими бывают только строки адреса. Ревизия, условия и ID остаются у своего замера.
        counts = Counter(obs["source"] for card in cards for claim in card["claims"]
                         for obs in claim["evidence"] if "source" in obs)
        sources = [label for label, count in counts.items() if count > 1]
        if sources:
            indices = {label: index for index, label in enumerate(sources)}
            options.append({**context, "schema": SHARED, "sources": sources,
                            "matches": [_pack(card, indices) for card in cards]})
    return min(options, key=lambda packet: len(canonical(packet).encode()))


def expand_context(context: dict) -> dict:
    """Восстановить справку от своего сервера; для проверки доверия нужен исходный журнал."""
    if context.get("schema") == NATIVE:
        return context
    if context.get("schema") not in (TABLE, SHARED):
        raise ValueError("unknown context schema")
    result = {**context, "schema": NATIVE}
    sources = result.pop("sources", None) if context["schema"] == SHARED else []
    if not isinstance(sources, list) or not all(isinstance(s, str) for s in sources):
        raise ValueError("invalid source table")
    result["matches"] = [_unpack(card, sources) for card in context["matches"]]
    return result
