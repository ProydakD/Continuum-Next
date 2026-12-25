#!/bin/sh
set -eu
[ "$#" -eq 1 ] || { echo 'Usage: ROLLBACK.sh COPY_DIR_OR_ZIP' >&2; exit 64; }
if command -v python3 >/dev/null 2>&1 && python3 -V >/dev/null 2>&1; then py=python3; else py=python; fi
exec "$py" -I -S -B -X utf8 - "$0" "$1" <<'PY'
from pathlib import Path
import hashlib, json, os, sys, tempfile, zipfile

home = Path(sys.argv[1]).resolve().parent
target = Path(sys.argv[2])
def check(cond):
    if not cond:
        raise SystemExit("Unexpected copy, link or digest; refusing rollback")

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def restore(dst, body):
    with tempfile.NamedTemporaryFile(dir=dst.parent, delete=False) as handle:
        handle.write(body)
    os.replace(handle.name, dst)

manifest, baseline = home / "files.json", home / "BASELINE.zip"
check(digest(manifest) == "94ff219119b2ccffa09e928ce0ec3e4a4d310032a1ca7f26ff8e9c7f31b92ba0")
info = json.loads(manifest.read_bytes())
check(target.exists() and not target.is_symlink() and digest(baseline) == info["base_zip"])
target = target.resolve()
check(target != home and target != (home / "MODIFIED_FILE.zip").resolve())
if target.is_file():
    check(digest(target) == info["modified_zip"])
    restore(target, baseline.read_bytes())
    check(digest(target) == info["base_zip"])
else:
    check(target.is_dir() and not (target / ".git").exists())
    with zipfile.ZipFile(baseline) as z:
        originals = {}
        for name, row in info["files"].items():
            dest = target / name
            check(dest.resolve() == dest and dest.is_file() and digest(dest) == row["new"])
            data = z.read(name) if row["old"] else None
            check(data is None or hashlib.sha256(data).hexdigest() == row["old"])
            originals[dest] = data
        for path, data in originals.items():
            if data is None:
                path.unlink()
            else:
                restore(path, data)
        for name, row in info["files"].items():
            path = target / name
            check(digest(path) == row["old"] if row["old"] else not path.exists())
print("restored", info["base"], "files", len(info["files"]))
PY
