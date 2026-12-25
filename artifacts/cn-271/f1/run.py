"""Из корня архива: python -I -B -X utf8 PATH/run.py LABEL CANDIDATE_DIR OUT_DIR."""
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys


label, candidate, output = sys.argv[1:]
test_name = "tests/test_271_history.py"
test = (Path(candidate) / test_name).read_bytes()
dest = Path(output)
dest.mkdir(parents=True, exist_ok=True)
code = (
    "import sys,unittest; sys.path[:0]=['.', 'tests']; "
    "exec(compile(sys.stdin.buffer.read(), 'tests/test_271_history.py', 'exec')); "
    "unittest.main(verbosity=2)"
)
argv = ["-I", "-B", "-X", "utf8", "-c", code]
files = {name: hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in (
    "continuum_next/__init__.py", "continuum_next/planning.py",
    "continuum_next/planning_history.py", "examples/planning_session.py",
    "tests/test_270_interfaces.py", "tests/test_270_planning.py")}
files[test_name] = hashlib.sha256(test).hexdigest()
proc = subprocess.run([sys.executable, *argv], input=test, capture_output=True, timeout=100)
metadata = dict(python=platform.python_version(), system=platform.system(), argv=["python", *argv],
                stdin="candidate/" + test_name, cwd=Path.cwd().name, sha256=files)
for suffix, content in (
    ("stdout", proc.stdout), ("stderr", proc.stderr), ("exit", f"{proc.returncode}\n".encode()),
    ("json", (json.dumps(metadata, indent=2) + "\n").encode()),
):
    with (dest / f"{label}.{suffix}").open("xb") as stream:
        stream.write(content)
print(label, proc.returncode)
sys.exit(proc.returncode)
