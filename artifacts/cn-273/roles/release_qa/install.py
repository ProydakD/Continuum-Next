"""Create pip-free isolated venv, install from a fixed wheel, then expose offline MCP dependencies."""
from pathlib import Path
import json
import sys
import sysconfig

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gates import HERE, OLD, SITE, Gate, inventory, save, sha

kit, qa, label, *candidate = sys.argv[1:]
g = Gate(qa, kit, 'install-' + label)
wheel, expected = (Path(candidate[0]).resolve(strict=True), candidate[1]) if candidate else (g.old, OLD)
assert sha(wheel) == expected
version = '2.7.3' if candidate else '2.7.2'
assert wheel.name == f'continuum_next-{version}-py3-none-any.whl'
prefix = g.qa / label
assert not prefix.exists()
python = prefix / 'Scripts/python.exe'
cli = prefix / 'Scripts/continuum-next.exe'
g.run('create', [*SITE, '-m', 'venv', '--without-pip', prefix])
g.run('install', [*SITE, '-m', 'pip', '--isolated', '--disable-pip-version-check', '--no-cache-dir',
                  '--python', python, 'install', '--no-index', '--no-deps', '--no-compile', wheel])
assert g.run('version', [cli, '--version']).decode().strip() == f'continuum-next {version}'
smoke = """
from importlib.metadata import distribution, distributions
from importlib.util import find_spec
from pathlib import Path
import json, sys
import continuum_next as cn
m = distribution('continuum-next')
assert cn.__version__ == m.version == sys.argv[1]
assert m.metadata['Requires-Python'] == '>=3.11' and all('extra ==' in r for r in m.requires)
assert any(e.name == 'continuum-next' and e.value == 'continuum_next.cli:main' for e in m.entry_points)
assert Path(cn.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
assert [d.name for d in distributions()] == ['continuum-next']
assert not any(find_spec(k) for k in ('mcp','tree_sitter','numpy','httpx','pip'))
print(json.dumps(dict(prefix=sys.prefix, path=cn.__file__, version=m.version, distributions=[d.name for d in distributions()])))
"""
g.run('import', [python, *SITE[1:], '-c', smoke, version])
libs = prefix / 'Lib/site-packages'
installed = inventory(libs / 'continuum_next')
assert installed
save(g.logs/'modules.json', installed)
for script in ('check', 'extra'):
    stage = 'after' if candidate else 'before'
    raw = g.run(script, [python, *SITE[1:], g.kit/f'tools/{script}_273.py', '--repo', libs, '--stage', stage])
    item = json.loads(raw)
    assert item['ok'] and item['version'] == version
    if candidate:
        assert not item['failures'] and item.get('foreign_miss_votes', 0) == 0
# Enable local optional dependencies only after the standalone wheel has passed.
offline = Path(sysconfig.get_paths()['purelib']).resolve(strict=True)
assert not (offline/'continuum_next').exists()
(libs/'qa-dependencies.pth').write_text(f'import site; site.addsitedir({str(offline)!r})' + '\n', encoding='utf-8')
extra = """
import importlib.metadata as m
import json, sys, continuum_next, mcp
from pathlib import Path
assert Path(continuum_next.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
assert m.version('mcp') == '2.3.0' and m.version('continuum-next') == sys.argv[1]
print(json.dumps(dict(imported=continuum_next.__file__, mcp=mcp.__file__, packages={d.name:d.version for d in m.distributions()})))
"""
g.run('mcp-import', [python, *SITE[1:], '-c', extra, version])
assert sha(wheel) == expected
g.status(ok=True, version=version, standalone=True, modules=len(installed), wheel=str(wheel),
         wheel_sha256=expected, prefix=str(prefix), mcp_from=str(offline))
