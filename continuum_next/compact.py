"""Табличный транспорт уже отобранного контекста. Не меняет решение об отборе."""
from __future__ import annotations

from .ledger import canonical


NATIVE = "continuum.context/1"
TABLE = "continuum.context-table/1"


def _table(rows: list[dict], first: tuple[str, ...]) -> dict:
    keys = {key for row in rows for key in row}
    columns = [k for k in first if k in keys] + sorted(keys.difference(first))
    return {"columns": columns, "rows": [[row.get(key) for key in columns] for row in rows]}


def _rows(table: dict) -> list[dict]:
    # В проекциях claims и evidence отсутствующие необязательные поля не сериализованы.
    return [{k: v for k, v in zip(table["columns"], row, strict=True) if v is not None}
            for row in table["rows"]]


def _pack(card: dict) -> dict:
    claims, observations, checks = [], [], {}
    for row in card["claims"]:
        claim = dict(row)
        for obs in claim.pop("evidence"):
            item = {"claim": row["id"], **obs}
            check = item.pop("verification", None)
            if check:
                checks[check["number"]] = check
                item["check_no"] = check["number"]
            observations.append(item)
        claims.append(claim)
    return {**card, "claims": _table(claims, ("id", "usable", "state", "requires", "text")),
            "evidence": _table(observations, ("id", "claim", "active", "stance", "source", "text")),
            "checks": list(checks.values())}


def _unpack(card: dict) -> dict:
    result = dict(card)
    claims = _rows(result["claims"])
    by_id = {c["id"]: c for c in claims}
    checks = {c["number"]: c for c in result.pop("checks")}
    for claim in claims:
        claim["evidence"] = []
    for obs in _rows(result.pop("evidence")):
        if "check_no" in obs:
            obs["verification"] = checks[obs.pop("check_no")]
        by_id[obs.pop("claim")]["evidence"].append(obs)
    return {**result, "claims": claims}


def compact_context(context: dict) -> dict:
    """Меньшее из двух представлений по байтам UTF-8. Малые карточки часто выгоднее как есть."""
    if context.get("schema") != NATIVE:
        raise ValueError("compact_context requires a context/1 result")
    packed = {**context, "schema": TABLE, "matches": [_pack(card) for card in context["matches"]]}
    if len(canonical(packed).encode()) >= len(canonical(context).encode()):
        return context
    return packed


def expand_context(context: dict) -> dict:
    """Восстановить справку от своего сервера; для проверки доверия нужен исходный журнал."""
    if context.get("schema") == NATIVE:
        return context
    if context.get("schema") != TABLE:
        raise ValueError("unknown context schema")
    return {**context, "schema": NATIVE, "matches": [_unpack(card) for card in context["matches"]]}
