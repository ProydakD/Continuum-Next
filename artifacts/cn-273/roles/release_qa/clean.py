"""Unpack an independent clean tree, compare every file, run first negative gate."""
from pathlib import Path
import json
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gates import BASE, HERE, Gate, delta, inventory, sha

kit, qa, archive = sys.argv[1:]
g = Gate(qa, kit, 'clean')
previous = json.loads((HERE/'base/result.json').read_bytes())
assert previous['archive'] == sha(Path(archive))
src = g.qa/'candidate'
assert not src.exists()
with zipfile.ZipFile(archive) as z:
    assert z.comment.decode() == BASE
    z.extractall(src)
files = inventory(src)
assert not delta(files, json.loads((HERE/'base/manifest.json').read_bytes()))
g.status(base=BASE, archive=previous['archive'], files=len(files), manifest=previous['manifest'])
g.matrix('repo', src, baseline=True)
g.status(ok=True, first_after_exit=1)
