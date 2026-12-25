"""Compare installed modules with wheel bytes from a clean working directory."""
from hashlib import sha256
import json
from pathlib import Path
import sys
import zipfile

import continuum_next

wheel=Path(sys.argv[1])
root=Path(continuum_next.__file__).resolve().parent
assert root.is_relative_to(Path(sys.prefix).resolve())
with zipfile.ZipFile(wheel) as package:
    names=sorted(p for p in package.namelist() if p.startswith("continuum_next/") and p.endswith(".py"))
    assert set(names)=={p.relative_to(root.parent).as_posix() for p in root.rglob("*.py")}
    diffs=[n for n in names if (root.parent/n).read_bytes()!=package.read(n)]
print(json.dumps(dict(sha256=sha256(wheel.read_bytes()).hexdigest(),version=continuum_next.__version__,
                      imported=str(root.relative_to(sys.prefix)),checked=len(names),differences=diffs)))
raise SystemExit(1 if diffs else 0)
