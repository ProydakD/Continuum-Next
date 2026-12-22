"""Табличный транспорт и опциональный добор в бюджет уже ранжированного контекста."""
from __future__ import annotations

from collections.abc import Callable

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


def _included(context: dict) -> set[tuple]:
    records = set()
    for card in context["matches"]:
        key = card["task_id"]
        records.add((key,))
        for group in ("claims", "attempts"):
            records.update((key, group, row["id"]) for row in card[group])
    return records


def fit_context(render: Callable[[int], dict], budget: int, candidates: int) -> dict:
    """До четырёх проб на том же снимке. Не заменяем уже попавшие в ответ группы."""
    initial = render(budget)
    best = compact_context(initial)
    if len(initial["matches"]) == candidates and not any(card["truncated"] for card in initial["matches"]):
        return best
    kept = _included(initial)
    low, high = budget, min(4 * budget, 262144)
    trial = min(2 * budget, high)
    for _ in range(4):
        if trial <= low:
            break
        native = render(trial)
        compact = compact_context(native)
        if len(canonical(compact).encode()) > budget:
            high = trial - 1
        else:
            low = trial
            included = _included(native)
            if included > kept:
                best, kept = compact, included
            if len(native["matches"]) == candidates and not any(card["truncated"] for card in native["matches"]):
                break
        trial = (low + high + 1) // 2
    return best


def expand_context(context: dict) -> dict:
    """Восстановить справку от своего сервера; для проверки доверия нужен исходный журнал."""
    if context.get("schema") == NATIVE:
        return context
    if context.get("schema") != TABLE:
        raise ValueError("unknown context schema")
    return {**context, "schema": NATIVE, "matches": [_unpack(card) for card in context["matches"]]}
