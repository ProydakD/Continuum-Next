"""Выбор и замер на двух *открытых* проектах. Никаких параметров фазы и seed."""
from argparse import ArgumentParser
from cProfile import Profile
from dataclasses import asdict
from fractions import Fraction
from itertools import product
from pathlib import Path
from statistics import mean
from time import perf_counter, process_time
import tracemalloc

import continuum_next

from .adaptation import ADAPT, BASELINE, aggregate, cell_score, run_project
from .adaptation_policy import CELLS, POLICIES, Params, Policy
from .adaptation_records import execute
from .evidence import digest, require, save
from .judge import audit_iv
from .worlds import generate


def _fitness(worlds, name, params):
    results = []
    rates = []
    for public, private in worlds:
        cells, cost = {}, 0
        for cell in CELLS:
            policy = Policy(name, params)
            rows = [execute(policy, task, state, lambda key, value: value)
                    for task, state in zip(public["scenarios"][cell], private["scenarios"][cell], strict=True)]
            cells[cell] = cell_score(rows, private["s"])
            cost += sum(r.counts["cost"] for r in rows)
        ratio = {cell: Fraction(score["solved"], score["eligible"]) for cell, score in cells.items()}
        changed = mean(ratio[c] for c in CELLS[1:])
        rates.append(changed)
        results.append({"project": public["project"], "cells": cells, "cost": cost,
                        "changed": float(changed), "stable": float(ratio["000"])})
    return {"name": name, "params": asdict(params) if name == "ADAPT" else None,
            "projects": results, "changed": float(mean(rates)), "cost": sum(r["cost"] for r in results)}


def tune():
    worlds = [generate("IV", "open", 41224, index) for index in range(2)]
    for public, private in worlds:
        audit_iv(public, private)
    grid = product((0.25, 0.5, 0.75), (0, 0.25, 0.5), (0, 2, 4))
    simple = [_fitness(worlds, name, ADAPT) for name in POLICIES[:-1]]
    adaptive = [_fitness(worlds, "ADAPT", Params(*p)) for p in grid]

    def key(row):
        return -row["changed"], row["cost"]

    return {"worlds": [digest([p, q]) for p, q in worlds], "candidates": simple + adaptive,
            "baseline": min(simple, key=key)["name"], "adapt": min(adaptive, key=key)["params"]}


def profile(out: Path):
    dirs, reports = [], []
    for index in range(2):
        public, private = generate("IV", "open", 41224, index)
        work = out / public["project"]
        dirs.append(work)
        recording = tracemalloc.is_tracing()
        if not recording:
            tracemalloc.start()
        try:
            start, cpu = perf_counter(), process_time()
            with Profile() as timing:
                result = run_project(public, private, work)
            wall_s, cpu_s = perf_counter() - start, process_time() - cpu
            peak = None if recording else tracemalloc.get_traced_memory()[1]
        finally:
            if not recording:
                tracemalloc.stop()
        timing.create_stats()
        phases = {name: {"calls": values[1], "self_s": values[2], "cumulative_s": values[3]}
                  for (filename, _, name), values in timing.stats.items()
                  if (Path(filename).name, name) in {
                      ("adaptation_records.py", "write"), ("adaptation_records.py", "execute"),
                      ("adaptation_policy.py", "plan"), ("adaptation_policy.py", "_rank"),
                      ("adaptation_policy.py", "learn"), ("adaptation_policy.py", "_drift"),
                      ("judge_events.py", "observe_iv"), ("judge_events.py", "judge_iv"),
                      ("judge_audit.py", "audit_iv"), ("evidence.py", "file_hash")}}
        reports.append({"project": public["project"], "wall_s": wall_s, "cpu_s": cpu_s,
                        "peak_python_bytes": peak, "disk_bytes": sum(p.stat().st_size for p in work.iterdir()),
                        "version": continuum_next.__version__, "phases": phases,
                        "tokens": None, "paid_requests": 0})
        save(work / "result.json", result)
    summary = aggregate(dirs, out)
    save(out / "profile.json", reports)
    return summary


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("command", choices=["tune", "profile"])
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.command == "tune":
        selection = tune()
        save(args.out / "selection.json", selection)
        print(selection["baseline"], selection["adapt"])
    else:
        from .evidence import read
        selection = read(args.out / "selection.json")
        require(selection["baseline"] == BASELINE and selection["adapt"] == asdict(ADAPT),
                "freeze differs from open selection")
        profile(args.out)
