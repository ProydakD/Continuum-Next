"""Чтение конкретных опубликованных файлов без импорта/запуска кода из архивов."""
from __future__ import annotations

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from continuum_next import Store


def check(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def recount_research(root: Path) -> dict:
    export = json.loads((root / "project/docs/research/E008-RESULTS.json").read_bytes())
    raw = (root / "artifacts/e008-001/E008-FINAL-EVALUATION-002.json").read_bytes()
    fingerprint = sha256(raw).hexdigest()
    check(fingerprint == export["source"]["sha256"], "unexpected E008 source")
    result = json.loads(raw)
    primary = result["primary"]
    worlds = list(primary["world_scores"].values())
    check(not result["fixture"] and len(worlds) == primary["n_independent_worlds"] == 60, "E008 sample")
    rates = {name: mean(w[name] for w in worlds) for name in worlds[0]}
    for pair, contrast in primary["contrasts"].items():
        left, right = pair.split("-", 1)
        check(abs(rates[left] - rates[right] - contrast["estimate"]) < 1e-10, pair)
    return {"source_sha256": fingerprint, "worlds": len(worlds), "assigned": primary["assigned_successors"],
            "failed_or_unverified": primary["failed_or_unverified"],
            "rates_percent": {k: round(v * 100, 4) for k, v in rates.items()},
            "checked_contrasts": len(primary["contrasts"])}


def reference(kind: str, events: list) -> dict:
    if kind == "queue":
        return dict(events)
    if kind == "peak":
        return {key: max([0] + [v for k, v in events if k == key]) for key in "ABC"}
    return {key: 50 + sum(v for k, v in events if k == key) for key in "ABC"}


def replay(root: Path, path: Path) -> dict:
    folder = root / ".continuum/comparisons/handoff-live-01"
    plan = json.loads((folder / "plan.json").read_bytes())
    with (folder / "transfers.csv").open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    by_key = {(r["trace"], int(r["step"]), r["arm"]): r for r in rows}
    check(len(rows) == len(by_key) == 1800, "archive key collision or incomplete panel")
    exact = dict.fromkeys(plan["arms"], 0)
    longest = dict.fromkeys(plan["arms"], 0)
    passed = 0
    store = Store(path)
    for trace in plan["traces"]:
        name, kind = trace["name"], trace["kind"]
        wrong = dict.fromkeys(plan["arms"], 0)
        history = []
        task = store.create_task(name, "Recompute all fields", "Publish prefix")
        for i, batch in enumerate([trace["prefix"], *trace["batches"]]):
            delta = [[p, *pair] for p, pair in enumerate(batch, len(history) + 1)]
            history.extend(batch)
            writer = Store(path, actor=f"producer-{i}")
            claim = writer.claim_task(task["id"], expected_revision=task["revision"])
            task = writer.checkpoint_task(task["id"], "Next batch", f"through {len(history)}",
                                          expected_revision=claim["revision"], entries=[{
                                              "kind": "batch", "stream": name, "series": kind,
                                              "source_revision": 1, "changes": delta}])
            packet = store.handoff(task["id"])
            actual = packet["streams"][0]
            expected = reference(kind, history)
            check(actual["state"] == expected and actual["through"] == len(history), f"Next: {name}/{i}")
            if not i:
                continue
            passed += 1
            for arm in plan["arms"]:
                row = by_key[name, i, arm]
                match = json.loads(row["actual"]) == expected
                check(json.loads(row["truth"]) == expected and int(row["exact"]) == match, "archived score")
                exact[arm] += match
                wrong[arm] = 0 if match else wrong[arm] + 1
                longest[arm] = max(longest[arm], wrong[arm])
    check(passed == 600, "missing steps")
    with (root / ".continuum/comparisons/incremental-live-01/pairs.csv").open(encoding="utf-8-sig") as file:
        pairs = list(csv.DictReader(file))
    check(len(pairs) == 120, "unexpected incremental panel")
    return {"original_rows": len(rows), "exact": exact, "longest_incorrect_streak": longest,
            "next_exact_steps": passed, "next_tasks": len(plan["traces"]), "next_events": store.audit()["events"],
            "archived_incremental_pairs": len(pairs),
            "archived_flags": {k: sum(int(row[k]) for row in pairs)
                               for k in ("full", "incremental", "fault_full", "fault_incremental", "equal")}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--continuum", type=Path, default=Path("../Continuum"))
    parser.add_argument("--research", type=Path, default=Path("../ContinuumResearch"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=".") as scratch:
        print(json.dumps({"E008": recount_research(args.research),
                          "journal": replay(args.continuum, Path(scratch) / "replay.sqlite3")}, indent=2))
