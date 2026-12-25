"""Из корня архива: python -I -B -X utf8 PATH/discover.py LABEL CANDIDATE OUT_DIR."""
from hashlib import sha256
import json
from pathlib import Path
import platform
import subprocess
import sys


label, candidate, output = sys.argv[1:]
dest, tests = Path(output), Path(candidate).resolve() / "tests"
dest.mkdir(parents=True, exist_ok=True)
directory = "tests" if tests == Path("tests").resolve() else str(tests)
argv = ["-B", "-X", "utf8", "-m", "unittest", "discover", "-s", directory, "-p", "test_271_history.py", "-v"]
inputs = {name: Path(name) for name in (
    "continuum_next/__init__.py", "continuum_next/planning.py",
    "continuum_next/planning_history.py", "examples/planning_session.py")}
for name in ("test_270_interfaces.py", "test_270_planning.py", "test_271_history.py"):
    inputs["tests/" + name] = tests / name
hashes = {name: sha256(path.read_bytes()).hexdigest() for name, path in inputs.items()}
proc = subprocess.run([sys.executable, *argv], capture_output=True, timeout=100)
metadata = dict(python=platform.python_version(), system=platform.system(), cwd=Path.cwd().name,
                argv=["python", *[arg.replace(str(tests), "$CANDIDATE/tests") for arg in argv]], sha256=hashes)
for suffix, content in (
    ("stdout", proc.stdout), ("stderr", proc.stderr), ("exit", f"{proc.returncode}\n".encode()),
    ("json", (json.dumps(metadata, indent=2) + "\n").encode()),
):
    with (dest / f"{label}.{suffix}").open("xb") as stream:
        stream.write(content)
print(label, proc.returncode)
sys.exit(proc.returncode)
