#!/bin/sh
# Только для отдельной копии wheel; не меняет окружение Python или журнал.
set -eu
if [ "$#" -ne 1 ]; then
    echo "usage: ROLLBACK.sh /path/to/copy/continuum.whl" >&2
    exit 2
fi
if [ -z "${PYTHON:-}" ]; then
    if command -v python3 >/dev/null 2>&1; then PYTHON=python3; else PYTHON=python; fi
fi
exec "$PYTHON" -I -B - "$0" "$1" <<'PY'
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

old = "b611e50703be80aba48562af51eb653c22aad7f425f134f12ddd22577f0b3a20"
new = "e95e65b2ab16ae11cf045a348344c0e23146532bdc861d24beac8f191b7f55bc"
here = Path(sys.argv[1]).resolve().parent
path = Path(sys.argv[2])
if not path.is_file() or path.is_symlink() or path.stat().st_nlink != 1:
    sys.exit("Expected a regular, independent copy.")
path = path.resolve()
if path.is_relative_to(here / "wheel") or path.is_relative_to(here.parent / "cn-2140" / "wheel"):
    sys.exit("Refusing to overwrite a release wheel. Use a copy.")
if hashlib.sha256(path.read_bytes()).hexdigest() != new:
    sys.exit("Not a verified 2.14.1 wheel copy; nothing changed.")
source = here.parent / "cn-2140" / "wheel" / "continuum_next-2.14.0-py3-none-any.whl"
with tempfile.TemporaryDirectory(dir=path.parent) as scratch:
    tmp = Path(scratch) / "continuum.whl"
    if source.is_file():
        tmp.write_bytes(source.read_bytes())
    else:
        tmp.write_bytes(path.read_bytes())
        subprocess.run(["git", "apply", "--binary", "--no-index", "-p1", "-R", here / "wheel.patch"],
                       cwd=scratch, check=True)
    if hashlib.sha256(tmp.read_bytes()).hexdigest() != old:
        sys.exit("Baseline checksum mismatch; nothing changed.")
    if hashlib.sha256(path.read_bytes()).hexdigest() != new:
        sys.exit("Target changed during verification.")
    tmp.chmod(stat.S_IMODE(path.stat().st_mode))
    os.replace(tmp, path)
print("restored 2.14.0", hashlib.sha256(path.read_bytes()).hexdigest(), path)
PY
