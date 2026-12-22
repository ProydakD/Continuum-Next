"""Наблюдаемые различия preview для перестановок одного и того же отчёта."""
from itertools import permutations
import json
from pathlib import Path
import tempfile

from continuum_next import Store
from continuum_next.ledger import canonical
from continuum_next.suggestions import suggest


def panel():
    def row(**fields):
        return dict(source="ci", conditions="linux", project_version="v1") | fields

    check = row(check="time", output="1 passed")
    link = row(hypothesis="contract", depends_on=["time"])
    block = row(check="time", blocked="bench", seconds=3, cost=0)
    measurement = row(check="time", actual=10, op="<=", expected=9)
    return {
        "scoped": [check, {**check, "conditions": "mac"}, link],
        "blocked": [measurement, block, link],
        "disagreement": [measurement, {**measurement, "actual": 8}, link],
        "thresholds": [measurement, {**measurement, "expected": 11}, block],
        "different_kinds": [measurement, check],
        "incomplete": [measurement, row(check="time", output="1 skipped", seconds=1, cost=0)],
    }


def signature(preview, order):
    # Для сравнения вернёмся к номерам строк исходного (не переставленного) примера.
    return canonical({
        # Декларация общей цели находится у первого результата. Важен состав
        # группы, но не расположение этой декларации внутри неё.
        "candidates": sorted((order[c["signal"]], c["type"], c["impact"], c["claims"],
                              c["auto_eligible"]) for c in preview["candidates"]),
        "entries": sorted((e for c in preview["candidates"] for e in c["entries"]), key=lambda e: e["id"]),
        "skipped": sorted((order[s["signal"]], s["reason"]) for s in preview["skipped"]),
        "groups": sorted(sorted(order[i] for i in g["signals"]) for g in preview["groups"]),
    })


def measure():
    with tempfile.TemporaryDirectory() as work:
        store = Store(Path(work) / "panel.db")
        task = store.create_task("CI", "Сопоставить", "Проверить", version="v1")["id"]
        anchor = store.audit()
        report = {}
        for case, rows in panel().items():
            outcomes = set()
            count = 0
            for order in permutations(range(len(rows))):
                preview = suggest(store, task, [rows[i] for i in order])
                outcomes.add(signature(preview, order))
                count += 1
            report[case] = {"orders": count, "outcomes": len(outcomes)}
        assert store.audit() == anchor
        return report


if __name__ == "__main__":
    print(json.dumps(measure(), sort_keys=True))
