"""Физический запуск на изолированных каталогах; файлы БД не переносятся."""

import json
import os
import platform
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from .audit import certify
from .common import BRANCHES, HERE, PROJECT, canonical, check, digest, execute, worker, write
from .delivery import deliver
from .trial import PHASES


def utc():
    return datetime.now(timezone.utc).isoformat()


def _hash(path):
    return sha256(path.read_bytes()).hexdigest()


def _db_hashes(root):
    return {f.name: _hash(f) for f in root.glob("*.db*") if f.is_file()}


def _versions():
    import continuum_next

    package = Path(continuum_next.__file__).resolve().parent
    core = digest({p.relative_to(package).as_posix(): _hash(p) for p in package.rglob("*.py")})
    check(continuum_next.__version__ == "2.7.2"
          and core == "a17f61bd9f0a6851c9f1fa82bf15920c5f4e80c98b92b0d988572ab8b0053e1b",
          "expected the pinned 2.7.2 Python files")
    _, node, _ = execute(["node", "--version"], root=HERE)
    return dict(python=platform.python_version(), node=node.decode().strip(),
                version=continuum_next.__version__, python_tree_sha256=core)


def trajectory(branch, restart, root):
    root.mkdir()
    schedule = [[step] for step in PHASES] if restart else [list(PHASES)]
    physical, steps = [], []
    for group in schedule:
        before = _db_hashes(root)
        if physical:
            check(before and before == physical[-1]["files_after"], "database continuity")
        started = utc()
        record = worker("trial", [branch, *group], root)
        steps.extend(record.pop("steps"))
        physical.append(dict(record, steps=group, started=started, finished=utc(),
                             files_before=before, files_after=_db_hashes(root), exit=0))
    check(len({row["pid"] for row in physical}) == len(schedule), "PID reused; inconclusive")
    certificate = certify(steps, branch)
    return steps, physical, certificate


def run(output):
    physical = dict(parent=os.getpid(), started=utc(), environment=_versions(), runs={})
    result = dict(project=PROJECT, kind="program", trajectories={}, comparisons={})
    with TemporaryDirectory(dir=output) as temp:
        for branch in BRANCHES:
            previous = None
            for mode in ("continuous", "restart"):
                label = branch + "-" + mode
                root = Path(temp) / label
                steps, trace, proof = trajectory(branch, mode == "restart", root)
                raw = canonical(steps)
                physical["runs"][label] = trace
                file = output / (label + ".json")
                write(file, raw + b"\n")
                check(canonical(json.loads(file.read_bytes())) == raw, "trajectory write")
                result["trajectories"][label] = proof
                if previous is not None:
                    check(previous == raw, "semantic mismatch after restart")
                    migration = steps[2]["decision"]
                    result["comparisons"][branch] = dict(
                        semantic_equal=True, bytes=len(raw), first=migration["first"]["port"],
                        first_hit=migration["probes"][0]["reply"] is not None,
                        route_cost=len(migration["probes"]), patch=steps[-1]["decision"]["patch"])
                previous = raw
        check(result["trajectories"]["FULL-restart"] == result["trajectories"]["SQL-restart"],
              "FULL vs SQL discrepancy")
        result["js"] = deliver(output / "js", Path(temp) / "FULL-restart" / "modified")
    physical["finished"] = utc()
    write(output / "physical.json", canonical(physical) + b"\n")
    write(output / "program.json", canonical(result) + b"\n")
    print("journey", digest(result), canonical(result["comparisons"]).decode())
    return result
