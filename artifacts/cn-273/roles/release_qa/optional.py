"""Expose the local site directory including pywin32.pth only in the isolated QA environments."""
from pathlib import Path
import json
import sys
import sysconfig

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gates import HERE, OLD, SITE, Gate, inventory, sha

kit, qa, label = sys.argv[1:]
g = Gate(qa, kit, 'optional-' + label)
previous = HERE / ('install-' + label)
prefix = g.qa / label
libs = prefix / 'Lib/site-packages'
python = prefix / 'Scripts/python.exe'
version = '2.7.2' if label == 'old' else '2.7.3'
wheel = OLD if label == 'old' else json.loads((HERE/'candidate/result.json').read_bytes())['pinned_wheel']
for name in ['create', 'install', 'version', 'import', 'check', 'extra']:
    command = json.loads((previous/f'{name}.command.json').read_bytes())
    assert command['exit'] == 0
    assert command['stdout']['sha256'] == sha(previous/f'{name}.stdout')
assert json.loads((previous/'import.stdout').read_bytes())['version'] == version
installed = json.loads((previous/'modules.json').read_bytes())
assert installed == inventory(libs / 'continuum_next')
offline = Path(sysconfig.get_paths()['purelib']).resolve(strict=True)
assert not (offline/'continuum_next').exists()
assert (offline/'pywin32.pth').is_file()
pth = libs/'qa-dependencies.pth'
pth.write_text(f'import site; site.addsitedir({str(offline)!r})\n', encoding='utf-8')
extra = """
import importlib.metadata as m
import json, sys, continuum_next, mcp, pywintypes
from pathlib import Path
assert Path(continuum_next.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
assert m.version('mcp') == '2.3.0' and m.version('continuum-next') == sys.argv[1]
print(json.dumps(dict(imported=continuum_next.__file__, mcp=mcp.__file__, packages={d.name:d.version for d in m.distributions()})))
"""
g.run('mcp-import', [python, *SITE[1:], '-c', extra, version])
g.status(ok=True, version=version, standalone=True, modules=len(installed), wheel_sha256=wheel,
         prefix=str(prefix), mcp_from=str(offline), pth=sha(pth), pywin32=sha(offline/'pywin32.pth'))
