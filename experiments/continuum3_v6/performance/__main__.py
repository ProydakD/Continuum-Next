"""Автономные прогоны II. Не запускает final."""

import argparse
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import json
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys
import tempfile
from time import perf_counter_ns as clock

from .streams import canonical, digest, plans
from ..memory import provenance
from ..oracle import replay


WORKER = [sys.executable, "-B", "-X", "utf8", "-m", "experiments.continuum3_v6.performance.worker"]
POLICY = dict(journal_mode="wal", synchronous=2, page_size=4096, wal_autocheckpoint=1000)


def utc():
    return datetime.now(timezone.utc).isoformat()


def line(file, obj):
    file.write(canonical(obj) + b"\n")


def split(commands):
    groups = [[]]
    for i, c in enumerate(commands):
        if c["op"] == "reopen":
            groups.append([])
        else:
            groups[-1].append((i, c))
    return groups


def assignments(plan):
    for block, order in enumerate(plan["blocks"]):
        for slot, arm in enumerate(order):
            yield dict(project=plan["project"], case=plan["phase"], block=block, slot=slot, arm=arm,
                       visible_sha256=plan["visible_sha256"], count=len(plan["commands"]))


def trial(a, plan, expected, raw, db, wheel, budget):
    """Сравнение ответов и транспорт находятся за границей локальной операции."""
    commands = plan["commands"]
    parts, errors = [], []
    anchor = None
    wall = 0
    count = 0
    first = None
    for part, steps in enumerate(split(commands)):
        remaining = max(1, budget - wall) if budget else 0
        prepare = clock()
        job = canonical(dict(arm=a["arm"], wheel=wheel, commands=[c for _, c in steps],
                             path=str(db), profile=a["case"] == "profile", bound_ns=remaining))
        launch = clock()
        proc = subprocess.run(WORKER, input=job, capture_output=True)
        end = clock()
        if proc.returncode:
            errors.append("child process failed")
            parts.append(dict(exit=proc.returncode, stderr=proc.stderr.decode(errors="replace")[-2000:],
                              stdout=proc.stdout.decode(errors="replace")[-1000:]))
            break
        seg = json.loads(proc.stdout)
        replies = seg.pop("events")
        decode = seg["decoded"] - seg["reading"]
        startup = seg["ready"] - launch - decode
        check = clock()
        trace = []
        if part:
            i = steps[0][0] - 1
            cost = anchor + startup + seg["opened"] - seg["start"]
            trace.append((i, "reopen", None, cost, None, None, None))
        for (i, c), (start, stop, answer, probe) in zip(steps, replies, strict=False):
            trace.append((i, c["op"], answer, stop - start, probe, start, stop))
        for i, op, result, ns, probe, start, stop in trace:
            violations = []
            if ns <= 0:
                violations.append("nonpositive_time")
            if digest(result) != expected[i]:
                violations.append("answer")
            if violations:
                errors.extend(violations)
                if first is None:
                    first = dict(step=i, expected=expected[i], observed=digest(result), violations=violations)
            line(raw, dict(**a, step=i, hash=digest(commands[i]), action=op, result=result, cost=ns,
                           violations=violations, probe=probe, start=start, end=stop))
            count += 1
        if seg["policy"] != POLICY:
            errors.append("sqlite policy mismatch")
        if seg["error"] or len(replies) != len(steps):
            errors.append(seg["error"] or "missing responses")
        seg.update(exit=proc.returncode, stderr=proc.stderr.decode(errors="replace"),
                   launch=launch, received=end, startup_ns=startup, input_ns=launch - prepare,
                   transport_ns=decode + end - seg["done"], verification_log_ns=clock() - check)
        wall += seg["done"] - seg["start"] - seg["instrument_ns"] + (startup if part else 0)
        anchor = seg["done"] - seg["closing"]
        parts.append(seg)
        if errors:
            break
    if count != len(commands):
        errors.append("incomplete")
    return dict(**a, parts=parts, completed=count, errors=errors, first=first,
                wall_ns=None if errors else wall)


def run(out, phase, wheel, budget_s):
    from .report import summarize

    out.mkdir(parents=True, exist_ok=False)
    started = utc()
    t = clock()
    inputs = list(plans(phase))
    schedule = [a for p in inputs for a in assignments(p)]
    setup_ns = clock() - t
    with (out / "assignments.jsonl").open("xb") as f:
        for a in schedule:
            line(f, a)
    with (out / "streams.jsonl").open("xb") as f:
        for p in inputs:
            line(f, p)
    by_name = {p["project"]: p for p in inputs}
    if len(by_name) != len(inputs) or len({p["visible_sha256"] for p in inputs}) != len(inputs):
        raise ValueError("duplicate project")
    answers = {}
    t = clock()
    with (out / "reference.jsonl").open("xb") as f:
        for p in inputs:
            values = replay(p["commands"])
            it = iter(values)
            hashes = [digest(None if c["op"] == "reopen" else next(it)) for c in p["commands"]]
            answers[p["project"]] = hashes
            line(f, dict(project=p["project"], replies_sha256=digest(values), step_sha256=hashes))
    ref_ns = clock() - t
    root = Path(__file__).resolve().parents[1]
    hashes = {path.relative_to(root).as_posix(): sha256(path.read_bytes()).hexdigest()
              for module in ("performance", "memory", "oracle", "sql")
              for path in sorted((root / module).glob("*.py"))}
    sources = {p.name: sha256(p.read_bytes()).hexdigest() for p in out.glob("*.jsonl")}
    manifest = dict(protocol="continuum.transfer/6", started=started, phase=phase, final=False,
                    wheel=provenance(wheel), python=sys.version, sqlite=sqlite3.sqlite_version,
                    os=platform.platform(), clock="perf_counter_ns", script_hashes=hashes,
                    input_sha256=sources, prepare_ns=setup_ns, independent_replay_ns=ref_ns,
                    child=["python", *WORKER[1:]], budget_s=budget_s)
    (out / "manifest.json").write_bytes(canonical(manifest))
    with (out / "trials.jsonl").open("xb") as log, gzip.open(out / "events.jsonl.gz", "xb", compresslevel=3) as raw:
        for n, a in enumerate(schedule):
            project = a["project"]
            with tempfile.TemporaryDirectory(dir=out) as folder:
                result = trial(a, by_name[project], answers[project], raw, Path(folder) / "ii.db",
                               str(wheel) if wheel else None, int(budget_s * 1e9))
                result["ended"] = utc()
                line(log, result)
                log.flush()
                raw.flush()
            print(n + 1, len(schedule), project, a["arm"], result["completed"], result["wall_ns"],
                  result["errors"], flush=True)
    report = summarize(out, export=True)
    print(canonical(report["status"]).decode(), flush=True)
    if report["status"]["invalid"]:
        return 2
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("scale", "dev", "profile", "check"), required=True)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--budget-s", type=int, default=0, help="Ограничение на ветвь только в scale")
    args = parser.parse_args()
    if args.budget_s < 0 or args.budget_s and args.phase != "scale":
        parser.error("time limits only for scale diagnostics")
    return run(**vars(args))


if __name__ == "__main__":
    sys.exit(main())
