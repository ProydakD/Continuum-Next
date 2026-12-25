#!/bin/sh
set -eu
[ "$#" -eq 1 ] || { echo 'Usage: ROLLBACK.sh COPY_DIR_OR_ZIP' >&2; exit 64; }
if command -v python >/dev/null 2>&1 && python -V >/dev/null 2>&1; then py=python; else py=python3; fi
exec "$py" -I -S -B -X utf8 - "$0" "$1" <<'PY'
from pathlib import Path
import hashlib, json, os, sys, tempfile, zipfile

home, target = Path(sys.argv[1]).resolve().parent, Path(sys.argv[2])
def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def require(value):
    if not value:
        raise SystemExit("Unexpected content; refusing rollback")

require(target.exists() and not target.is_symlink())
target=target.resolve()
baseline=home/'BASELINE.zip'
manifest=home/'files.json'
require(digest(manifest) == '8ade57c136118b6038fcd29ab92b8b6d0a6dcad699ced42553d10682fc3a5518')
state=json.loads(manifest.read_bytes())
require(digest(baseline) == state['base_zip'])
def replace(dst,content):
    with tempfile.NamedTemporaryFile(dir=dst.parent,delete=False) as handle:
        handle.write(content)
    os.replace(handle.name,dst)
if target.is_file():
    require(target!=(home/'MODIFIED_FILE.zip').resolve() and digest(target)==state['modified_zip'])
    replace(target,baseline.read_bytes())
    require(digest(target)==state['base_zip'])
else:
    require(target.is_dir() and not (target/'.git').exists())
    with zipfile.ZipFile(baseline) as z:
        for name,row in state['files'].items():
            f=target/name
            require(f.is_file() and f.resolve()==f and f.resolve().is_relative_to(target)
                    and digest(f)==row['new'])
            if row['old'] is not None:
                require(hashlib.sha256(z.read(name)).hexdigest()==row['old'])
        for name,row in state['files'].items():
            f=target/name
            if row['old'] is None:
                f.unlink()
            else:
                replace(f,z.read(name))
                require(digest(f)==row['old'])
print('RESTORED 2.7.0',state['base_zip'])
PY
