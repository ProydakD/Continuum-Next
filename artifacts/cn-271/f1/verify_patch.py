"""Из 2.7.0: python -I -B -X utf8 PATH/verify_patch.py EMPTY_DIR. Без записи в репозиторий."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parent
target = Path(sys.argv[1]).resolve()
target.mkdir()
code = "continuum_next/planning_history.py"
test = "tests/test_271_history.py"
(target / code).parent.mkdir()
(target / code).write_bytes(Path(code).read_bytes())
(target / ".gitattributes").write_bytes(Path(".gitattributes").read_bytes())

for flags in (["--check"], []):
    argv = ["git", "-c", "core.autocrlf=false", "apply", "--whitespace=error-all", *flags, str(root / "f1.patch")]
    process = subprocess.run(argv, cwd=target, capture_output=True, timeout=30)
    if process.stdout:
        sys.stdout.buffer.write(process.stdout)
    if process.stderr:
        sys.stderr.buffer.write(process.stderr)
    print(json.dumps(dict(argv=argv[:-1] + ["$F1/f1.patch"], exit=process.returncode)))
    if process.returncode:
        sys.exit(process.returncode)

expected = json.loads((root / "discover-candidate.json").read_bytes())["sha256"]
for name in (code, test):
    digest = hashlib.sha256((target / name).read_bytes()).hexdigest()
    print(json.dumps(dict(name=name, sha256=digest, matches=digest == expected[name])))
    if digest != expected[name]:
        sys.exit(1)
