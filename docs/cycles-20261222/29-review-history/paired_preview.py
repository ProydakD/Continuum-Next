"""Попарное сравнение плана на одном снимке после 500 подтверждений без новых замеров."""
import json
import tempfile
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from unittest.mock import patch

from compare_replacements import exhaustive
from continuum_next import Store, impact
from tools.benchmark_reviews import _seed


def baseline(store, conn, workspace, changes, previous):
    return exhaustive(impact._reviews(store, conn, workspace), changes, previous)


def measure():
    with tempfile.TemporaryDirectory() as work:
        store = Store(Path(work) / "paired.db", actor="paired")
        _seed(store, "linux")
        _seed(store, "windows")
        store.rebuild_index()
        for step in range(1, 501):
            item = impact.change("fixture:api", version="AB"[step % 2], conditions="linux", reason="Смена схемы")
            report = store.impact(**item)
            store.impact(**item, confirm=report["digest"])
        audit = store.audit()
        if audit["events"] != 506:
            raise AssertionError(audit["events"])
        methods = {"exhaustive": baseline, "early_stop": impact._replacements}
        changes = [impact.change("fixture:api", version="B", conditions="linux", reason="Смена схемы")]
        samples = []
        with store._tx() as conn:
            reference = impact.plan(store, conn, "lab", changes, full_scan=True)
            for pair in range(22):
                row = {}
                for name in (list(methods) if pair % 2 == 0 else list(reversed(methods))):
                    with patch.object(impact, "_replacements", methods[name]):
                        start = perf_counter_ns()
                        result = impact.plan(store, conn, "lab", changes)
                        row[name] = round((perf_counter_ns() - start) / 1e6, 3)
                    if result != reference:
                        raise AssertionError(f"review mismatch: {pair}, {name}")
                if pair >= 2:
                    samples.append(row)
        return {"mode": "synthetic", "reviews": 500, "events": audit["events"], "replay_equal": True,
                "median_ms": {name: round(median(row[name] for row in samples), 3) for name in methods},
                "early_stop_faster": sum(row["early_stop"] < row["exhaustive"] for row in samples),
                "pairs_ms": samples}


if __name__ == "__main__":
    print(json.dumps(measure(), indent=2))
