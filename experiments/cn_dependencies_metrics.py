"""Открытый диагностический подсчёт E2: единица — направление, роль и область связи."""
from __future__ import annotations

from collections import Counter
from statistics import mean

from continuum_next.ledger import canonical


def compare(actual: list[dict], expected: list[dict]) -> dict:
    def index(rows: list[dict]) -> dict:
        items = {canonical([r["from"], r["to"], r["relation"], r["scope"]]): r for r in rows}
        if len(items) != len(rows):
            raise ValueError("duplicate typed edge")
        return items

    seen, truth = index(actual), index(expected)
    return {"tp": len(seen.keys() & truth.keys()), "fp": len(seen.keys() - truth.keys()),
            "fn": len(truth.keys() - seen.keys()),
            "false": [seen[key] for key in sorted(seen.keys() - truth.keys())],
            "missed": [truth[key] for key in sorted(truth.keys() - seen.keys())]}


def score(rows: list[dict]) -> dict:
    def ratio(n, d):
        return n / d if d else None

    def rates(tp, fp, fn):
        return {"precision": ratio(tp, tp + fp), "recall": ratio(tp, tp + fn),
                "f1": ratio(2 * tp, 2 * tp + fp + fn)}

    totals = Counter()
    by_project = {}
    for row in rows:
        counts = {key: row["comparison"][key] for key in ("tp", "fp", "fn")}
        totals.update(counts)
        by_project.setdefault(row["project"], Counter()).update(counts)
    micro = rates(**totals)
    macro = {}
    for key in micro:
        values = [rates(**counts)[key] for counts in by_project.values()]
        measured = [v for v in values if v is not None]
        macro[key] = {"value": mean(measured) if measured else None, "defined": len(measured)}
    return {"counts": dict(totals), "micro": micro, "macro": macro, "projects": len(by_project),
            "cases": len(rows), "uncertain": sum(bool(r["issues"]) for r in rows),
            "uncertain_rate": ratio(sum(bool(r["issues"]) for r in rows), len(rows))}
