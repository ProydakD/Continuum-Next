"""Синтетические смены A → B → A в одной задаче. Не принимает путь к рабочему журналу."""
from __future__ import annotations

import argparse
import json
import platform
import sqlite3
import sys
import tempfile
from collections import defaultdict, deque
from hashlib import sha256
from pathlib import Path
from statistics import median
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from continuum_next import Store, impact, search_index


def _evidence(step: int, conditions: str) -> dict:
    return {"kind": "evidence", "id": f"probe-{step}", "claim": "schema", "text": "Измерение",
            "source": "fixture:api", "conditions": conditions, "version": "AB"[step % 2], "stance": "supports"}


def _seed(store: Store, conditions: str) -> str:
    key = store.create_task("Контракт " + conditions, "Проверка", "Сравнить")["id"]
    store.claim_task(key, expected_revision=1, lease_seconds=7200)
    store.checkpoint_task(key, "Сравнить", "Версия A", expected_revision=2, release=False, entries=[
        {"kind": "claim", "id": "schema", "text": "Проверена схема"}, _evidence(0, conditions)])
    return key


def _elapsed(start: int) -> float:
    return (perf_counter_ns() - start) / 1e6


def _measure(root: Path, sizes: list[int], repeats: int, *, publish: bool) -> list:
    store = Store(root / ("observations.db" if publish else "receipts.db"), actor="study")
    task = _seed(store, "linux")
    control = _seed(store, "windows")
    store.rebuild_index()
    timings = defaultdict(lambda: deque(maxlen=10))
    results = []
    revision = 3
    for step in range(1, sizes[-1] + 1):
        fresh = _evidence(step, "linux")
        item = impact.change(fresh["source"], conditions="linux", version=fresh["version"], reason="Смена схемы")
        start = perf_counter_ns()
        preview = store.impact(**item)
        timings["preview"].append(_elapsed(start))
        touched = preview["tasks"] + preview.get("receipt_tasks", [])
        if [row["task_id"] for row in touched] != [task] or preview["affected_tasks"] != int(publish or step == 1):
            raise AssertionError(f"unexpected review scope at {step}")
        if step >= 2 and preview["restorations"][0]["replaces"] != {"version": "AB"[(step - 1) % 2]}:
            raise AssertionError(f"wrong identity replaced at {step}")
        if step in sizes:
            with store._tx() as conn:
                if not search_index._ready(conn, "lab"):
                    raise AssertionError("index not ready")
                if impact.plan(store, conn, "lab", [item], full_scan=True) != preview:
                    raise AssertionError(f"review differs from replay at {step}")
        start = perf_counter_ns()
        applied = store.impact(**item, confirm=preview["digest"])
        timings["confirm"].append(_elapsed(start))
        if applied["status"] != "applied":
            raise AssertionError(f"review not applied at {step}")
        revision += 1
        if publish:
            start = perf_counter_ns()
            store.checkpoint_task(task, "Сравнить", "Новый замер", expected_revision=revision,
                                  release=False, entries=[fresh])
            timings["publish"].append(_elapsed(start))
            revision += 1
        if step not in sizes:
            continue
        reads = defaultdict(list)
        for _ in range(repeats):
            start = perf_counter_ns()
            packet = store.handoff(task)
            reads["handoff"].append(_elapsed(start))
            start = perf_counter_ns()
            indexed = store.context(task_id=task, for_use=True)
            reads["context_index"].append(_elapsed(start))
            start = perf_counter_ns()
            replay = store.context(task_id=task, for_use=True, full_scan=True)
            reads["context_replay"].append(_elapsed(start))
            if indexed != replay:
                raise AssertionError(f"context differs from replay at {step}")
        expected = ["stale"] * step + ["reported"] if publish else ["stale"]
        if [row["applicability"] for row in packet["evidence"]] != expected:
            raise AssertionError(f"old evidence revived or new measurement lost at {step}")
        state = packet["claims"][0]["state"]
        if state != ("supported" if publish else "stale") or store.get_task(control)["revision"] != 3:
            raise AssertionError(f"wrong claim state or control changed at {step}")
        audit = store.audit()
        if audit["events"] != revision + 3 or audit["tasks"] != 2:
            raise AssertionError(f"unexpected audit at {step}")
        results.append({"reviews": step, "events": audit["events"], "observations": len(expected),
                        "state": state, "replay_equal": True, "write_window": len(timings["confirm"]),
                        "median_ms": {name: round(median(values), 3) for name, values in (timings | reads).items()}})
    return results


def benchmark(sizes: list[int], repeats: int) -> dict:
    if (not sizes or any(type(n) is not int or n < 1 for n in sizes) or sorted(set(sizes)) != sizes
            or type(repeats) is not int or not 1 <= repeats <= 100):
        raise ValueError("use increasing positive sizes and repeats 1..100")
    files = ("tools/benchmark_reviews.py", "continuum_next/impact.py", "continuum_next/freshness.py",
             "continuum_next/search_index.py", "continuum_next/store.py")
    with tempfile.TemporaryDirectory() as work:
        return {"schema": "continuum.review-study/1", "mode": "synthetic", "read_repeats": repeats,
                "python": platform.python_version(), "system": platform.system(), "sqlite": sqlite3.sqlite_version,
                "sha256": {file: sha256((ROOT / file).read_bytes()).hexdigest() for file in files},
                "receipts_only": _measure(Path(work), sizes, repeats, publish=False),
                "new_observations": _measure(Path(work), sizes, repeats, publish=True)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", type=int, default=[10, 100, 500])
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--output", type=Path, help="Новый файл JSON вместо stdout")
    args = parser.parse_args()
    if args.output and (args.output.exists() or not args.output.parent.is_dir()):
        parser.error("--output: укажите новый файл в существующем каталоге")
    result = json.dumps(benchmark(args.sizes, args.repeats), ensure_ascii=False, indent=2) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8", newline="\n") as out:
            out.write(result)
    else:
        sys.stdout.buffer.write(result.encode())
