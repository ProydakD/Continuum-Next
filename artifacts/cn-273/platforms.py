"""Дополнительные прогоны только на временных профилях. Docker без сети."""
from pathlib import Path
import argparse

from run_record import run


parser = argparse.ArgumentParser(description=__doc__)
for name in ("repo", "interop", "out"):
    parser.add_argument("--" + name, type=Path, required=True)
args = parser.parse_args()
root = args.repo.resolve()
args.out.mkdir(parents=True)
command = ["-B", "-X", "utf8", "-m", "unittest", "discover", "-s", "tests", "-p"]
linux = run(args.out / "linux", ["docker", "run", "--pull=never", "--rm", "--network", "none",
                                  "-v", f"{root}:/checkout:ro", "-w", "/checkout",
                                  "python:3.13-slim-bookworm", "python", *command, "test_261_scope.py", "-v"])
interop = run(args.out / "interop", [args.interop.resolve(), *command, "test_mempalace_interop.py", "-v"], cwd=root)
for result in (linux, interop):
    result.check_returncode()
    if b"skipped" in result.stderr or b"Ran 0 tests" in result.stderr:
        raise ValueError("unexecuted test")
