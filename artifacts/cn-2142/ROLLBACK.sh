#!/bin/sh
# Работает только с отдельной копией wheel. Не открывает журнал и не запускает pip.
set -eu
if [ "$#" -ne 1 ]; then
    echo "usage: ROLLBACK.sh /path/to/independent-copy.whl" >&2
    exit 2
fi
if [ -z "${PYTHON:-}" ]; then
    if command -v python3 >/dev/null 2>&1; then PYTHON=python3; else PYTHON=python; fi
fi
exec "$PYTHON" -I -B - "$0" "$1" <<'PY'
from hashlib import sha256
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

old = "e95e65b2ab16ae11cf045a348344c0e23146532bdc861d24beac8f191b7f55bc"
new = "e2f8ab3530a03ad1d6b00b0828a2934644e5da1a9422092c8536d11fe0cfbbc1"
here = Path(sys.argv[1]).resolve().parent
path = Path(sys.argv[2])
if not path.is_file() or path.is_symlink() or path.stat().st_nlink != 1:
    sys.exit("Expected a regular independent copy.")
path = path.resolve()
source = here.parent / "cn-2141" / "wheel" / "continuum_next-2.14.1-py3-none-any.whl"
if path.is_relative_to(here / "wheel") or path.is_relative_to(source.parent):
    sys.exit("Refusing to overwrite a release. Use an independent copy.")
content = path.read_bytes()
if sha256(content).hexdigest() != new:
    sys.exit("Not the verified 2.14.2 wheel; nothing changed.")
with tempfile.TemporaryDirectory(dir=path.parent) as scratch:
    tmp = Path(scratch) / "case.whl"
    if source.is_file():
        tmp.write_bytes(source.read_bytes())
    else:
        # В отдельной распакованной поставке прежние байты восстанавливает обратная половина патча.
        tmp.write_bytes(content)
        subprocess.run(["git", "-c", "core.autocrlf=false", "apply", "--no-index",
                        "--binary", "-p1", "-R", here / "wheel.patch"], cwd=scratch, check=True)
    if sha256(tmp.read_bytes()).hexdigest() != old:
        sys.exit("Baseline checksum mismatch; nothing changed.")
    if path.is_symlink() or path.stat().st_nlink != 1 or path.read_bytes() != content:
        sys.exit("Target changed during verification.")
    tmp.chmod(stat.S_IMODE(path.stat().st_mode))
    os.replace(tmp, path)
print("restored 2.14.1", sha256(path.read_bytes()).hexdigest(), path)
PY
