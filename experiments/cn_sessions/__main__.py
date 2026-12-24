"""Подготовка, выдача и закрытие одноразовых сессий без вызова API модели."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from pathlib import Path
import platform
import random
import shutil
import sqlite3
import subprocess
import sys
from time import time

import continuum_next

from .cases import evaluation, passes, reference, training
from .journal import advice, digest, file_hash, observations, prefix, read, save, status, store, wire
from .reader import BUDGET, INSTRUCTION, LAUNCHER, prompt
from .report import ARMS, counters, export, recount


def engine_digest(engine):
    return digest({p.relative_to(engine).as_posix(): file_hash(p) for p in engine.rglob("*.py")})


def freeze(root):
    engine = root / "engine"
    sources = {"continuum_next": Path(continuum_next.__file__).parent,
               "experiments/cn_sessions": Path(__file__).parent,
               "experiments/cn_experience": Path(__file__).parent.parent / "cn_experience"}
    for package, origin in sources.items():
        target = engine / package
        target.mkdir(parents=True)
        for path in origin.glob("*.py"):
            shutil.copyfile(path, target / path.name)
    (engine / "experiments" / "__init__.py").touch()
    return engine_digest(engine)


def block(root, case, rng, step):
    methods = {f"p{n}": i for i, n in enumerate(rng.sample(range(100, 1000), 3), 1)}
    history, current = observations(case, methods)
    panels = {r["method"]: r for r in current if case.family != "direct" or status(r) != "miss"}
    available = {m: methods[m] for m in panels}
    if not all(reference(case.family, args) == expected for args, expected in case.public + case.hidden):
        raise ValueError("projection disagrees with product")
    checks = [passes(case.check(patch)) and passes(case.check(patch, hidden=True)) for patch in case.patches()]
    if not any(checks) or all(checks):
        raise ValueError("fixture needs a positive and a negative control")
    bases = {}
    for mode, prior in (("current", []), ("shared", history)):
        base = root / "vault" / f"base-{step}-{mode}"
        start = time()
        policy = prefix(base, case, methods, prior, current)
        bases[mode] = base, policy, time() - start

    for arm in rng.sample(ARMS, len(ARMS)):
        tag = rng.randbytes(10).hex()
        folder = root / "readers" / tag
        folder.mkdir(parents=True)
        (folder / "run.py").write_bytes(LAUNCHER.encode())
        home = root / "vault" / tag
        base, policy, preparation = bases["shared" if arm in ("S0", "N1") else "current"]
        start = time()
        shutil.copytree(base, home)
        (home / "profile").mkdir()
        before = store(home).audit()["anchor"]
        note = advice(home, arm, policy, methods, history, current)
        if store(home).audit()["anchor"] != before:
            raise ValueError("recommend changed journal")
        spec = dict(key=policy["task_id"], family=case.family, methods=methods,
                    sources={m: r["source"] for m, r in panels.items()},
                    recommendation=note and note["recommendation"], prompt=prompt(case, available, note))
        save(home / "spec.json", spec)
        save(home / "case.json", asdict(case))
        source = root / "engine" / "continuum_next" / (case.symbol.split(".")[0] + ".py")
        yield dict(id=tag, strategy=arm, history="shared-prefix", project="continuum-next",
                   projection_source=source.name, source_sha=file_hash(source),
                   family=case.family, task=case.symbol, step=step, repeat=1, model="gpt-6.3-astra", effort="xhigh",
                   solvable=any(status(r) == "hit" for r in current), stale_risk=case.family in ("stale", "refusal"),
                   candidates=available, case_sha=digest(asdict(case)), spec_sha=digest(spec),
                   input_sha=digest(prompt(case, available, None)), panels_sha=digest(panels),
                   prefix_sha=before, snapshot_sha=digest([before, policy, available]),
                   history_sha=digest(note and note["observations"]), input_step=current[0]["step"],
                   history_steps=sorted({r["step"] for r in history}) if note else [],
                   preparation_seconds=preparation, memory_seconds=time() - start)


def prepare(root, *, dev, seed, candidate=None, runner="native"):
    if root.is_relative_to(Path(__file__).resolve().parents[2]):
        raise ValueError("use a new directory outside the repository")
    if not dev and continuum_next.__version__ != "2.7.0":
        raise ValueError("freeze 2.7.0 first")
    root.mkdir(parents=True, exist_ok=False)
    for name in ("public", "vault", "readers"):
        (root / name).mkdir()
    rng = random.Random(f"{seed}:dev" if dev else seed)
    started = time()
    engine_sha = freeze(root)
    cases = training() if dev else evaluation()
    assignments = [row for i, case in enumerate(cases, 1) for row in block(root, case, rng, i)]
    series = f"cn-p5-{seed}-{'dev' if dev else 'reader'}-{digest(assignments)[:12]}"
    plan = dict(series=series, seed=seed, dev=dev,
                project="continuum-next", model="gpt-6.3-astra", effort="xhigh", isolation="open", runner=runner,
                primary="N1 vs S0; verified/solvable", inference="one project, descriptive only",
                stopping="one round, one assignment per task and arm, no replacement",
                breakeven="cumulative per verified success incl. failures+setup; strict saving, "
                          "no quality loss or false accepts, sustained through final step; seconds and tokens",
                tie="equal result; stable method order after planner tie-breaks",
                tools=dict(python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                           continuum=continuum_next.__version__, engine_sha=engine_sha, candidate=candidate),
                budget=BUDGET, instruction=INSTRUCTION, assignments=assignments, prepared=time(),
                reader_launcher_sha=digest(LAUNCHER),
                preparation_seconds=time() - started)
    save(root / "public" / "plan.json", plan)
    save(root / "public" / "assignments.json", assignments)
    save(root / "vault" / "anchor.json", digest(plan))
    export(root, plan)
    return dict(plan_sha=digest(plan), assignments=len(assignments), instruction=INSTRUCTION)


def lifecycle(root, operation, tag=None, usage=None, status="complete"):
    plan = read(root / "public" / "plan.json")
    if digest(plan) != read(root / "vault" / "anchor.json"):
        raise ValueError("plan changed")
    if operation == "export":
        export(root, plan)
        return recount(root / "public")
    if operation == "list":
        return [dict(id=a["id"], directory=str(root / "readers" / a["id"]),
                     status=next((k for k in ("verdict", "sealed", "start")
                                  if (root / "vault" / a["id"] / (k + ".json")).exists()), "ready"))
                for a in plan["assignments"]]
    item = next((a for a in plan["assignments"] if a["id"] == tag), None)
    if item is None:
        raise ValueError("unknown assignment")
    folder = root / "readers" / tag
    home = root / "vault" / tag
    engine = root / "engine"
    if engine_digest(engine) != plan["tools"]["engine_sha"]:
        raise ValueError("engine changed")
    if operation == "assign":
        if (list(folder.iterdir()) != [folder / "run.py"] or digest(LAUNCHER) != plan["reader_launcher_sha"]
                or (folder / "run.py").read_bytes() != LAUNCHER.encode()):
            raise ValueError("reader folder changed")
        save(home / "start.json", dict(start=time(), assignment=item, plan_sha=digest(plan)))
        return dict(id=tag, directory=str(folder), plan_sha=digest(plan))
    if not (home / "start.json").exists() or (home / "verdict.json").exists():
        raise ValueError("not an active assignment")
    lock = home / "busy"
    lock.touch(exist_ok=False)
    try:
        if not (home / "sealed.json").exists():
            save(home / "sealed.json", dict(at=time(), usage=counters(usage), status=status))
        elif usage is not None or status != "complete":
            raise ValueError("usage already sealed")
        subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", engine / "experiments/cn_sessions/judge.py",
                        home], check=True, timeout=30, cwd=home / "profile")
    finally:
        lock.unlink()
    export(root, plan)
    return dict(id=tag, status="recorded")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for op in ("prepare", "list", "assign", "record", "export", "recount"):
        sub = commands.add_parser(op)
        sub.add_argument("root", type=Path)
        if op == "prepare":
            sub.add_argument("--dev", action="store_true")
            sub.add_argument("--candidate")
            sub.add_argument("--runner", choices=("codex-exec", "native"), default="native")
            sub.add_argument("--seed", type=int, default=27005)
        if op in ("assign", "record"):
            sub.add_argument("id")
        if op == "record":
            sub.add_argument("--usage", type=Path)
            sub.add_argument("--status", choices=("complete", "timeout", "tool_error", "lost"), default="complete")
        if op == "recount":
            sub.add_argument("--plan-sha")
    args = parser.parse_args()
    root = args.root.resolve()
    if args.command == "prepare":
        result = prepare(root, dev=args.dev, seed=args.seed, candidate=args.candidate, runner=args.runner)
    elif args.command == "recount":
        result = recount(root, expected_sha=args.plan_sha)
    else:
        usage = read(args.usage) if getattr(args, "usage", None) else None
        result = lifecycle(root, args.command, getattr(args, "id", None), usage, getattr(args, "status", "complete"))
    print(wire(result))


if __name__ == "__main__":
    main()
