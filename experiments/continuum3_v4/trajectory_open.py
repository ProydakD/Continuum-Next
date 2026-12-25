"""Воспроизводимый открытый контроль T. Не создаёт контрольных миров финала."""

import argparse
import json
import platform
import time
from hashlib import sha256
from pathlib import Path

import continuum_next

from .memory import Memory
from .memory_journal import canonical
from .trajectory import profile_point, run_project, run_step
from .trajectory_analysis import aggregate
from .trajectory_metrics import read_rows, recount
from .worlds import generate


def _save(path, value):
    with path.open("xb") as file:
        file.write(canonical(value) + b"\n")


def _version():
    root = Path(__file__).parent
    files = [p for p in root.glob("*.py") if p.stem.startswith(("trajectory", "judge", "memory", "worlds"))]
    files.append(Path(continuum_next.store.__file__))
    return dict(python=platform.python_version(), continuum=continuum_next.__version__,
                sha256={p.name: sha256(p.read_bytes()).hexdigest() for p in files})


def project(out, index):
    public, private = generate("III", "open", 41224, index)
    path = out / str(index)
    version = _version()
    result = run_project(public, private, path)
    if result != recount(path, public, private):
        raise ValueError("III: offline replay mismatch")
    _save(path / "version.json", version)
    _save(path / "result.json", result)
    return dict(index=index, branches=result["branches"], costs=result["details"]["costs"])


def synchronous(out, *, resume):
    """Два реальных запуска процесса; путь и контрольная точка однозначны."""
    path = out / "synchronous"
    public, private = generate("III", "open", 41224, 1)
    records, spec = read_rows(out / "1")
    reference = [r for r in records if r["series"] == "own" and r["branch"] == "FULL"]
    profile = json.loads((out / "1" / "profile.json").read_bytes())
    end, start = (128, 64) if resume else (64, 0)
    if not resume:
        path.mkdir(parents=True, exist_ok=False)
    before = time.perf_counter_ns()
    with Memory(path / "FULL", mode="FULL", batch_size=1) as memory:
        opened = memory.audit()
        read_ns = time.perf_counter_ns()-before
        if resume:
            old = json.loads((path / "64.json").read_bytes())
            if old["point"]["audit"] != opened:
                raise ValueError("III: different head after process restart")
        clock = {}
        replay = []
        for i in range(start, end):
            item = run_step(memory, public["tasks"][i], private["tasks"][i], clock=clock)
            row = dict(series="own", branch="FULL", project=spec["project"], step=i+1,
                       task=public["tasks"][i]["id"], **item)
            if canonical(row) != canonical(reference[i]):
                raise ValueError(f"III: replay mismatch at step {i+1}")
            replay.append(row)
        point = profile_point(memory, end, clock)
    control = next(p for p in profile["own"]["FULL"] if p["step"] == end)
    if (point["audit"]["digest"] != control["audit"]["digest"]
            or point["projection_hash"] != control["projection_hash"]
            or point["audit"]["events"] <= 100 or point["audit"]["pages"] < 2):
        raise ValueError("III: audit, batch or page coverage mismatch")
    result = dict(start=start+1, end=end, matched=len(replay), open_and_audit_ns=read_ns,
                  recovery_cost=sum(r["judge"]["recovery_cost"] for r in replay),
                  cost=sum(r["judge"]["cost"] for r in replay), before=opened, point=point)
    _save(path / f"{end}.json", result)
    _save(path / f"{end}-rows.json", replay)
    return dict(matched=len(replay), cursor=point["audit"]["cursor"], pages=point["audit"]["pages"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("dense", "sparse", "sync", "resume", "aggregate"))
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.action == "aggregate":
        result = aggregate([args.out / "0", args.out / "1"], args.out / "tables")["comparisons"]
    elif args.action in ("dense", "sparse"):
        result = project(args.out, int(args.action == "sparse"))
    else:
        result = synchronous(args.out, resume=args.action == "resume")
    print(canonical(result).decode("utf-8"))


if __name__ == "__main__":
    main()
