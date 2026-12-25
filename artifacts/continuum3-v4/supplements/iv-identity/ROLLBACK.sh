#!/bin/sh
set -eu
[ "$#" -eq 1 ] || { echo "Usage: ROLLBACK.sh COPY_OF_MODIFIED_FILE" >&2; exit 64; }
if command -v python3 >/dev/null 2>&1 && python3 -V >/dev/null 2>&1; then py=python3; else py=python; fi
exec "$py" -I -S -B -X utf8 - "$0" "$1" <<'PY'
from pathlib import Path
import hashlib
import os
import sys
import tempfile

home = Path(sys.argv[1]).resolve().parent
target = Path(sys.argv[2])
old = (home / "BASELINE.py").read_bytes()
before = "60d74cdea1bae05a3edbd11e96a49af81eee26eb0f90a1102a19d50cdb019727"
after = "86771a65d4ba1a92a6ebfc635c71fdf53b0263365903124c1e21cf41ba3e3324"
if (hashlib.sha256(old).hexdigest() != before or target.is_symlink() or not target.is_file()
        or target.resolve().is_relative_to(home)
        or any((parent / ".git").exists() for parent in target.resolve().parents)
        or hashlib.sha256(target.read_bytes()).hexdigest() != after):
    raise SystemExit("Expected an exact external copy, not a working tree or a changed file.")
with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as fresh:
    fresh.write(old)
os.replace(fresh.name, target)
if target.read_bytes() != old:
    raise SystemExit("Rollback verification failed")
print("Restored " + before)
PY
