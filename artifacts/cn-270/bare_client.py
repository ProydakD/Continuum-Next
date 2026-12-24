"""Quick installed-wheel check with no extras, isolated runtime, no package downloads."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ART = Path(__file__).resolve().parent
PROJECT = ART.parents[1]
SNAPSHOT = json.loads((ART / "candidate270.snapshot.json").read_bytes())
INFO = json.loads((ART / "wheel.json").read_bytes())


def check(work):
    wheel = ART / INFO["name"]
    assert sha256(wheel.read_bytes()).hexdigest() == INFO["sha256"]
    python = work / "env" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    commands = []
    for name in ("examples/planning_session.py", "tests/test_cn_delivery.py",
                 "tests/test_270_delivery.py", "tests/test_270_planning.py"):
        target = work / name
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(PROJECT / name, target)
        assert sha256(target.read_bytes()).hexdigest() == SNAPSHOT["files"][name]

    def run(program, *args):
        argv = list(map(str, (program, *args)))
        p = subprocess.run(argv, cwd=work, capture_output=True, encoding="utf-8",
                           env={**os.environ, "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
                                "PYTHONPATH": "", "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INDEX": "1"})
        commands.append({"argv": argv, "exit": p.returncode, "stdout": p.stdout, "stderr": p.stderr})
        if p.returncode:
            print(json.dumps(commands[-1], ensure_ascii=False), file=sys.stderr)
            raise SystemExit(p.returncode)
        return p

    run(sys.executable, "-I", "-B", "-X", "utf8", "-m", "venv", "env")
    run(python, "-I", "-B", "-X", "utf8", "-m", "pip", "--isolated", "install", "--no-index",
        "--no-deps", "--no-compile", wheel)
    run(python, "-I", "-B", "-X", "utf8", "-c",
        "import sys, pathlib, continuum_next as c; print(c.__file__, c.__version__); "
        "assert c.__version__ == '2.7.0' and pathlib.Path(c.__file__).is_relative_to(sys.prefix)")
    run(python, "-I", "-B", "-X", "utf8", "-m", "pip", "--isolated", "check")
    test = run(python, "-B", "-X", "utf8", "-m", "unittest", "discover", "-s", "tests", "-p", "test_270*.py", "-v")
    assert "Ran 27 tests" in test.stderr and test.stderr.strip().endswith("OK")
    demo = json.loads(run(python, "-B", "-X", "utf8", "-m", "examples.planning_session", "demo").stdout)
    assert demo["reason"] == "direct_observation_required" and demo["completion"] == "verified"
    return dict(cwd=str(work), snapshot=SNAPSHOT["sha256"], wheel=INFO["sha256"], passed=27,
                python=sys.version, commands=commands)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    with tempfile.TemporaryDirectory(prefix="cn-wheel-") as directory:
        print(json.dumps(check(Path(directory)), indent=2, ensure_ascii=False))
