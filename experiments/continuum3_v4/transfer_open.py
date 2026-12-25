"""Воспроизводимые открытые контроли роли X, не подтверждающая выборка."""

import json
from pathlib import Path
import platform
import sys
import tempfile
from time import perf_counter_ns, process_time_ns

import continuum_next

from .evidence import digest, file_hash, read, require, save
from .transfer import aggregate, run_project
from .transfer_examples import auction_rule, auction_sessions, warehouse, warehouse_cases
from .worlds import generate


def _sample(work):
    rows = [json.loads(row) for row in (work / "transfer.jsonl").read_bytes().splitlines()]
    picked = {(r["branch"], r["task"]) for r in rows if r["event"] == "judge"
              and r["branch"] in ("FULL", "DONOR")
              and r["payload"]["kind"] in ("compatible", "exception")}
    return [r for r in rows if (r["branch"], r["task"]) in picked]


def run_open(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    records = auction_sessions()
    rule = auction_rule(records)
    save(out / "examples.json", dict(auction=records, rule=rule, warehouse=[
        dict(inputs=case, with_history=warehouse(case, rule), local_only=warehouse(case, None))
        for case in warehouse_cases()]))
    checks, profiles = [], []
    with tempfile.TemporaryDirectory(dir=out) as root:
        for phase, seed in (("open", 41224), ("check", 53224)):
            projects = []
            for index in range(4):
                inputs = generate("V", phase, seed, index)
                work = Path(root) / f"{phase}-{index}"
                wall, cpu = perf_counter_ns(), process_time_ns()
                result = run_project(*inputs, work)
                duration, own_cpu = perf_counter_ns() - wall, process_time_ns() - cpu
                save(work / "result.json", result)
                projects.append(work)
                audit = read(work / "transfer-audit.json")
                profiles.append(dict(phase=phase, index=index, wall_ns=duration, parent_cpu_ns=own_cpu,
                                     bytes=sum(f.stat().st_size for f in work.rglob("*") if f.is_file()),
                                     timings=read(work / "transfer-profile.json")))
                checks.append(dict(phase=phase, seed=seed, index=index, project=audit["project"],
                                   result_sha256=digest(result), events_sha256=file_hash(work / "transfer.jsonl"),
                                   public_sha256=audit["public_hash"], private_sha256=audit["private_hash"],
                                   graphs=audit["audit"]["shapes"], paths=audit["paths"]))
                if phase == "open" and index == 0:
                    save(out / "sample.json", {"events": _sample(work), "contrast": audit["contrast"]})
                    repeated = run_project(*inputs, Path(root) / "repeat")
                    require(result == repeated, "V: non-repeatable semantic result")
                    checks[-1]["repeated_sha256"] = digest(repeated)
            aggregate(projects, out / phase)
    here = Path(__file__).parent
    files = [*here.glob("transfer*.py"), *here.glob("test_transfer*.py"),
             *(here / name for name in ("judge_v.py", "worlds_transfer.py", "worlds.py",
                                        "memory.py", "memory_journal.py", "evidence.py")),
             Path(continuum_next.store.__file__)]
    save(out / "checks.json", dict(python=platform.python_version(), continuum=continuum_next.__version__,
                                    sources={p.name: file_hash(p) for p in files}, runs=checks))
    save(out / "profile.json", profiles)


if __name__ == "__main__":
    run_open(Path(sys.argv[1]))
