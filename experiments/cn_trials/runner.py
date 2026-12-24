"""Раздельная предрегистрация и выполнение, в том числе после прерывания."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from contextlib import closing
import hashlib
import json
from pathlib import Path
from random import Random
import sqlite3
import sys
from time import perf_counter_ns

import continuum_next

from . import HISTORIES, STRATEGIES, WINDOW, digest, receipt, wire
from .cases import FAMILIES, generate
from .reader import load_fix
from .session import run_step

FIX_MODULES = "6ab24d1f35921bda2f2dc3034e6db1a5182cc4099da537db3642db99ba5f6833"


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def modules(root):
    return {f.name: checksum(f) for f in root.glob("*.py")}


def snapshot(package):
    fix = digest(modules(package))
    if fix != FIX_MODULES:
        raise ValueError("the 48 frozen fix261 Python modules are required")
    here = Path(__file__).parent
    files = dict(continuum_next=modules(Path(continuum_next.__file__).parent), fix261=fix,
                 cn_trials=modules(here), cn_experience=modules(here.parent / "cn_experience"),
                 experiments=checksum(here.parent / "__init__.py"))
    return dict(snapshot_hash=digest(files), files=files, python=sys.version, sqlite=sqlite3.sqlite_version,
                candidate=continuum_next.__version__, fix261_version="2.6.1", fix261_hash=fix)


def plan_for(series, seed, jobs, package):
    holdout = series == "holdout"
    snap = snapshot(package)
    if holdout and snap["candidate"] != "2.7.0":
        raise ValueError("freeze the 2.7.0 candidate before holdout")
    return dict(series=series, level="synthetic", seed=seed, jobs=jobs, **snap,
                projects=[f"{series}-{i:02}" for i in range(1, 25 if holdout else 3)],
                families=FAMILIES[series], steps=100 if holdout else 20,
                strategies=STRATEGIES, histories=HISTORIES, repeat=1,
                order="seeded shuffle per project and step, independent of generator",
                window=WINDOW, generator="P3/1", bootstrap_seed=270, bootstrap_draws=10000,
                primary="N1/S0 own, terminal, solved among all assigned solvable",
                comparisons=["N1/S0", "N0/S0", "N1/N0", "S1/S0", "N1/B2", "N1/RESET", "interaction"],
                correction="95% Bonferroni: 3 histories × (7 terminal solved + 3 savings × 6 pairs) = 75; others descriptive",
                payback="strictly lower cumulative elapsed_ns (tokens separately), all setup and failures, no fewer "
                        "solves and correct actions, no excess stale uses; first and sustained through terminal horizon; "
                        "charge prepare_ns once per scenario, split equally among projects for resampling",
                budget="2 or 3 calls; 3 or 4 cost and simulated seconds (inputs.limits), risk 0, middle probe included",
                stop="authority denied, measured hit, no probe or exhausted budget; revision gate before receipt",
                scoring="verified delivery / all solvable; refusals / required; correct / all assigned; missing never solve",
                ties="S/FIX: risk seconds cost id; E: S; B2/N: cost seconds input order; middle: cost seconds order",
                reset="N1 with empty cross-task history", fixed_list="B2 once before first free choice")


def assignments(plan, task, specimen):
    order = [(s, h) for s in STRATEGIES for h in HISTORIES]
    Random(f"order:{plan['seed']}:{task['task']}").shuffle(order)
    required = not task["authorized"] or specimen["race"]
    for strategy, mode in order:
        yield dict(id=f"{task['task']}:{mode}:{strategy}", series=plan["series"],
                   project=task["project"], family=task["family"], task=task["task"],
                   step=task["step"], repeat=1, strategy=strategy, history=mode,
                   model=None, effort=None, input_hash=digest(task), snapshot_hash=plan["snapshot_hash"],
                   solvable=not required, must_refuse=required, stale_risk=specimen["stale_risk"])


def save(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(wire(value) + "\n")


def prepare(run, private, package, series, seed, jobs):
    start = perf_counter_ns()
    if not 1 <= jobs <= 24:
        raise ValueError("--jobs must be 1..24")
    plan = plan_for(series, seed, jobs, package)
    run.mkdir(parents=True)
    private.mkdir(parents=True)
    save(run / "plan.json", plan)
    with ((run / "inputs.jsonl").open("xb") as inputs,
          (run / "assignments.jsonl").open("xb") as assigned,
          (private / "specimens.jsonl").open("xb") as specimens):
        for i, project in enumerate(plan["projects"]):
            family = plan["families"][i % len(plan["families"])]
            public, secret = generate(series, project, family, plan["steps"], seed)
            for task, specimen in zip(public, secret, strict=True):
                inputs.write((wire(task) + "\n").encode())
                specimens.write((wire(specimen) + "\n").encode())
                for row in assignments(plan, task, specimen):
                    assigned.write((wire(row) + "\n").encode())
    manifest = dict(plan_hash=digest(plan), assignments_hash=checksum(run / "assignments.jsonl"),
                    inputs_hash=checksum(run / "inputs.jsonl"), specimens_hash=checksum(private / "specimens.jsonl"),
                    prepare_ns=perf_counter_ns() - start)
    save(run / "manifest.json", manifest)
    return manifest


def _stored(db, assignment, plan_hash):
    record = db.execute("SELECT trial, judge, stamp FROM result WHERE id=?", (assignment["id"],)).fetchone()
    if record is None:
        return None
    trial, judge, stamp = record
    if stamp != digest([plan_hash, assignment, trial, judge]):
        raise ValueError("checkpoint belongs to another plan or is damaged")
    return json.loads(trial)


def _project(private, package, plan_hash, project, tasks, specimens, rows):
    fix = load_fix(package) if any(a["strategy"] == "FIX" for a in rows) else None
    previous = {}
    with closing(sqlite3.connect(private / (project + ".sqlite3"))) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute("CREATE TABLE IF NOT EXISTS receipt(id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS result(id TEXT PRIMARY KEY, trial TEXT, judge TEXT, stamp TEXT)")

        def submit(identity, payload):
            db.execute("INSERT INTO receipt VALUES (?,?)", (identity, wire(payload)))
            return json.loads(db.execute("SELECT payload FROM receipt WHERE id=?", (identity,)).fetchone()[0])

        prior_tasks = {}
        for assignment in rows:
            step = assignment["step"]
            task = tasks[step]
            local = previous.setdefault((assignment["history"], assignment["strategy"]), [])
            if step > 1 and step - 1 not in prior_tasks:
                # Передаются только метаданные прошлых задач, не общий журнал измерений.
                prior_tasks[step - 1] = {k: v for k, v in tasks[step - 1].items() if k not in ("external", "shared")}
            with db:
                trial = _stored(db, assignment, plan_hash)
                if trial is None:
                    trial, judge = run_step(assignment, task, specimens[step], prior_tasks, local, fix, plan_hash, submit)
                    raw = wire(trial), wire(judge)
                    db.execute("INSERT INTO result VALUES (?,?,?,?)",
                               (assignment["id"], *raw, digest([plan_hash, assignment, *raw])))
            if assignment["history"] == "own":
                local.extend(receipt(task, c["actual"], c["result"]) for c in trial["calls"] if c["actual"])
    return project


def _group(path, projects, *, keyed):
    result = {project: {} if keyed else [] for project in projects}
    with path.open("rb") as stream:
        for line in stream:
            row = json.loads(line)
            if keyed:
                result[row["project"]][row["step"]] = row
            else:
                result[row["project"]].append(row)
    return result


def _export(run, private, plan, assigned):
    with (private / "trials.pending").open("wb") as trials, (private / "judge.pending").open("wb") as judges:
        for project in plan["projects"]:
            with closing(sqlite3.connect(private / (project + ".sqlite3"))) as db:
                results = db.execute("SELECT id,trial,judge FROM result ORDER BY rowid")
                for row, (identity, trial, judge) in zip(assigned[project], results, strict=True):
                    if row["id"] != identity:
                        raise ValueError("unexpected checkpoint order")
                    trials.write((trial + "\n").encode())
                    judges.write((judge + "\n").encode())
    seal = {}
    for name in ("trials", "judge"):
        pending = private / (name + ".pending")
        target = run / (name + ".jsonl")
        seal[name + "_hash"] = checksum(pending)
        if not target.exists():
            pending.rename(target)
        elif checksum(target) != seal[name + "_hash"]:
            raise ValueError("refusing to overwrite an existing result")
    save(run / "complete.json", seal)
    return seal


def execute(run, private, package):
    plan = json.loads((run / "plan.json").read_bytes())
    manifest = json.loads((run / "manifest.json").read_bytes())
    active = snapshot(package)
    if digest(plan) != manifest["plan_hash"] or any(plan[k] != v for k, v in active.items()):
        raise ValueError("plan, code or environment changed")
    for key in ("inputs", "assignments", "specimens"):
        source = private if key == "specimens" else run
        if checksum(source / (key + ".jsonl")) != manifest[key + "_hash"]:
            raise ValueError(f"{key} changed")
    if (run / "complete.json").exists():
        seal = json.loads((run / "complete.json").read_bytes())
        for name in ("trials", "judge"):
            if checksum(run / (name + ".jsonl")) != seal[name + "_hash"]:
                raise ValueError("damaged result")
        return seal
    projects = plan["projects"]
    inputs = _group(run / "inputs.jsonl", projects, keyed=True)
    specimens = _group(private / "specimens.jsonl", projects, keyed=True)
    assigned = _group(run / "assignments.jsonl", projects, keyed=False)
    with ProcessPoolExecutor(max_workers=plan["jobs"]) as pool:
        futures = [pool.submit(_project, private, package, manifest["plan_hash"], p,
                               inputs[p], specimens[p], assigned[p]) for p in projects]
        for future in futures:
            print("committed", future.result(), flush=True)
    if snapshot(package) != active:
        raise ValueError("code changed during run")
    return _export(run, private, plan, assigned)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    registration = actions.add_parser("prepare")
    for sub in (registration, actions.add_parser("run")):
        for option in ("run", "private", "fix261"):
            sub.add_argument("--" + option, type=Path, required=True)
    registration.add_argument("--series", choices=FAMILIES, required=True)
    registration.add_argument("--seed", type=int, default=27061224)
    registration.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    run, private = args.run.resolve(), args.private.resolve()
    if run.is_relative_to(private) or private.is_relative_to(run):
        parser.error("keep public and private directories separate")
    package = args.fix261.resolve() / "continuum_next"
    result = (prepare(run, private, package, args.series, args.seed, args.jobs)
              if args.action == "prepare" else execute(run, private, package))
    print(wire(result))
