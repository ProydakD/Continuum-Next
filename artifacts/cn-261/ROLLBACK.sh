#!/bin/sh
set -eu
[ "$#" = 1 ] || { echo "usage: ROLLBACK.sh path/to/copy.zip" >&2; exit 2; }
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if command -v python3 >/dev/null 2>&1; then py=python3; else py=python; fi
"$py" -I -B - "$here" "$1" <<'PY'
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
root,copy=map(Path,sys.argv[1:])
original=root/'BASELINE.zip'
if not copy.is_file() or copy.is_symlink() or any(copy.samefile(root/n) for n in ('BASELINE.zip','MODIFIED_FILE.zip')):
    raise SystemExit('pass a separate regular file')
blob=original.read_bytes()
if sha256(blob).hexdigest()!='57220c01b04b49b2d5f3bb86d0d1d430af182a800c082c017ebd0b60834e8fae' or sha256(copy.read_bytes()).hexdigest()!='371e96d58635c40f4820b1b45e91b1fcb005ef7302613fb34a4beaf9b5a960c8':
    raise SystemExit('unexpected archive hash')
with NamedTemporaryFile(dir=copy.parent,delete=False) as out:
    out.write(blob)
Path(out.name).replace(copy)
print(sha256(copy.read_bytes()).hexdigest())
PY
