"""Автономный запуск нового примера либо сверка существующей трассы без записей."""

import argparse
import json
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from ..memory import load_store, provenance
from .common import (ARMS, MODULE, PACKAGE, PRICES, PROJECT, ROOT, append, dump, encode,
                     environment, noise, require, sha, utc)
from .replay import replay
from .verify import prepare, verify


def sources():
    files = [*PACKAGE.glob("*.py"), *(PACKAGE / "project").glob("*")]
    for subdir in ["memory", "sql"]:
        files += [PACKAGE.parent / subdir / n for n in ("__init__.py", "journal.py")]
    files += [PACKAGE.parent / name for name in (
        "memory/history.py", "memory/wheel.py", "sql/storage.py", "sql/index.py")]
    return {f.relative_to(ROOT).as_posix(): sha(f.read_bytes()) for f in files}


def run_worker(out, work, wheel, arm, case, phases):
    argv = [sys.executable, "-B", "-X", "utf8", "-m", MODULE + ".worker", "--out", str(out),
            "--work", str(work), "--arm", arm, "--case", case, "--phases", phases]
    if wheel:
        argv.extend(["--wheel", str(wheel)])
    result = subprocess.run(argv, cwd=ROOT, env=environment(), capture_output=True, timeout=300)
    append(out / "processes.jsonl", {"arm": arm, "case": case, "phases": phases,
           "argv": argv, "stdout": result.stdout.decode(), "stderr": result.stderr.decode(),
           "exit": result.returncode})
    require(result.returncode == 0, f"worker {arm}/{case}/{phases}: {result.stderr.decode()}")


def run(out, wheel):
    out.mkdir(parents=True, exist_ok=True)
    require(not any(out.iterdir()), "fresh output folder required")
    (out / "example").mkdir()
    inputs = {"protocol": "continuum.transfer/6", "scope": "standalone-demo",
              "started": utc(), "source": sources(), "costs": PRICES, "wheel": provenance(wheel),
              "import": load_store(wheel).__file__, "python": platform.python_version(),
              "sqlite": sqlite3.sqlite_version, "os": platform.platform(),
              "node": subprocess.check_output(["node", "--version"], env=environment()).decode().strip()}
    dump(out / "inputs.json", inputs)
    (out / "noise.jsonl").write_bytes(b"".join(encode(r) + b"\n" for r in noise()))
    assignments = [{"project": PROJECT, "case": case, "arm": arm, "storage": storage,
                    "reader": mode, "sessions": ["ABC"] if arm == "live" else ["A", "B", "C"]}
                   for case in ("open", "hold") for arm, (storage, mode) in ARMS.items()]
    (out / "assignments.jsonl").write_bytes(b"".join(encode(a) + b"\n" for a in assignments))
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        comparison = Path(tmp) / "comparison"
        baseline = prepare(comparison)
        for assignment in assignments:
            arm, case = assignment["arm"], assignment["case"]
            work = Path(tmp) / f"{case}-{arm}"
            shutil.copytree(PACKAGE / "project", work)
            for phases in assignment["sessions"]:
                run_worker(out, work, wheel, arm, case, phases)
            print(f"{case}/{arm} completed", flush=True)
        verify(out / "example", comparison, baseline)
    require(inputs["source"] == sources(), "source changed during run")
    dump(out / "summary.json", replay(out))
    hashes = {p.relative_to(out).as_posix(): sha(p.read_bytes()) for p in out.rglob("*") if p.is_file()}
    dump(out / "result.json", {"ended": utc(), "sha256": hashes, "assignments": len(assignments)})


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path)
    mode.add_argument("--replay", type=Path)
    parser.add_argument("--wheel", type=Path, help="принятый 2.7.3; без аргумента — только dev 2.7.2")
    args = parser.parse_args()
    if args.replay:
        report = json.loads((args.replay / "result.json").read_bytes())
        for name, digest in report["sha256"].items():
            require(sha((args.replay / name).read_bytes()) == digest, f"changed: {name}")
        require(replay(args.replay) == json.loads((args.replay / "summary.json").read_bytes()),
                "replay differs")
        print(f"verified {report['assignments']} assignments")
    else:
        run(args.out.resolve(), args.wheel.resolve() if args.wheel else None)


if __name__ == "__main__":
    main()
