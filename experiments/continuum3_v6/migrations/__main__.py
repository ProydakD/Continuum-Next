"""Автономные dev/check и отдельный закрытый вход для координатора."""

import argparse
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import json
from pathlib import Path
import platform
import tempfile
import time

from .. import worlds
from ..memory import load_store, provenance
from .history import restart
from .policy import ARMS, BASELINES
from .runner import assign, digest, execute, write_json


def filesha(path):
    with path.open("rb") as file:
        return sha256(file.read()).hexdigest()


def sources(kit):
    exp = Path(__file__).resolve().parents[1]
    result = {}
    inputs = {"worlds": ("__init__", "migrations"), "oracle": ("__init__", "migrations", "journal", "encoding"),
              "sql": ("__init__", "journal", "storage", "index"),
              "memory": ("__init__", "journal", "wheel"),
              "migrations": tuple(p.stem for p in (exp / "migrations").glob("*.py"))}
    for package, modules in inputs.items():
        for module in modules:
            path = exp / package / f"{module}.py"
            result[path.relative_to(exp).as_posix()] = filesha(path)
    result["T5_LINK"] = filesha(exp.parent / "continuum3_v5/applicability/policy.py")
    result["migrations/METHOD.md"] = filesha(exp / "migrations/METHOD.md")
    for item in ["START.md", "TEAM.md", "research/TRANSFER6.md", "research/III-MIGRATIONS.md",
                 "agents/migrations.toml", "profiles/metrics.json", "evidence/open-i-iii.json"]:
        result[item] = filesha(kit / item)
    return result


def inputs(args):
    if args.final_count is not None:
        if not (args.nonce_file and args.selection and args.wheel) or args.final_count < 1:
            raise ValueError("final requires coordinator nonce, accepted wheel and selection")
        selected = json.loads(args.selection.read_bytes())
        if selected["baseline"] not in BASELINES or selected["wheel"] != provenance(args.wheel)["sha256"]:
            raise ValueError("invalid or unverified selection")
        if selected["protocol"] != digest(sources(args.kit)):
            raise ValueError("protocol changed after check")
        nonce = args.nonce_file.read_bytes()
        yield "final", worlds.closed_families("III", args.final_count, nonce=nonce)
    else:
        if args.nonce_file or args.selection:
            raise ValueError("unexpected final parameters")
        for split, count in (("dev", 4), ("check", 8)):
            yield split, (worlds.generate("III", split, i) for i in range(count))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--kit", type=Path, required=True)
    versions = parser.add_mutually_exclusive_group(required=True)
    versions.add_argument("--wheel", type=Path)
    versions.add_argument("--dev-272", action="store_true")
    parser.add_argument("--final-count", type=int)
    parser.add_argument("--nonce-file", type=Path)
    parser.add_argument("--selection", type=Path)
    args = parser.parse_args()
    started = time.perf_counter_ns()
    start_utc = datetime.now(timezone.utc).isoformat()
    origin = provenance(args.wheel)
    if args.wheel and origin["version"] != "2.7.3":
        raise ValueError("development requires --dev-272")
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise FileExistsError(out)
    histories = {}
    tasks = []
    splits = {}
    for split, families in inputs(args):
        splits[split] = []
        for family in families:
            project = family[0]["project"]
            links = family[0]["visible"]["links"]
            if project in histories or len(family) != 36:
                raise ValueError("overlapping or incomplete family")
            if any(row["visible"]["links"] != links or row["project"] != project for row in family):
                raise ValueError("changed history")
            histories[project] = links
            splits[split].append(project)
            tasks.extend(family)
    versions = dict(sources=sources(args.kit), python=platform.python_version(), origin=origin,
                    imported=str(load_store(args.wheel).__file__))
    plan = dict(utc=start_utc, splits=splits, arms=ARMS, versions=versions, protocol="continuum.transfer/6",
                selection=filesha(args.selection) if args.selection else None,
                closed_commitment=filesha(args.nonce_file) if args.nonce_file else None)
    write_json(out / "plan.json", plan)
    assign(tasks, out / "assignments.jsonl")
    write_json(out / "roster.json", {"III": splits["final" if args.final_count else "check"]})
    with tempfile.TemporaryDirectory(prefix="t6-mig-") as directory:
        recovered = restart(out, Path(directory), histories, args.wheel)
    print("III restarted:", origin["version"], len(histories), "families", flush=True)
    with gzip.GzipFile(filename=out / "events.jsonl.gz", mode="xb", compresslevel=2, mtime=0) as sink:
        times = {}
        for task in tasks:
            project = task["project"]
            tick = time.perf_counter_ns()
            for arm in ARMS:
                execute(task, arm, recovered[project]["SQL" if arm == "SQL" else "FULL"], sink)
            times[project] = times.get(project, 0) + time.perf_counter_ns() - tick
    from .checks import controls
    from .analysis import analyze

    write_json(out / "controls.json", controls(args.kit))
    result = analyze(tasks, out, plan, args.selection)
    if versions["sources"] != sources(args.kit):
        raise ValueError("protocol changed within run")
    write_json(out / "timing.json", dict(execution_ns=times, wall_ns=time.perf_counter_ns()-started,
                                        end_utc=datetime.now(timezone.utc).isoformat()))
    write_json(out / "sha256.json", {p.name: filesha(p) for p in out.iterdir() if p.is_file()})
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    if result["violations"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
