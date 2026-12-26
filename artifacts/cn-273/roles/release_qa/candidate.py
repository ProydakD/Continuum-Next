"""Independent apply / undo / reapply, then source + wheel validation and reproducible build."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gates import BASE, HERE, ISO, Gate, delta, inventory, save, sha

PATCH = '21f3b31d82cdc5f2075f5752bcf52dfd455320538368667892c0cb54b745a7e6'
kit, qa, package, sha256 = sys.argv[1:]
wheel = Path(package).resolve(strict=True)
assert sha(wheel) == sha256
g = Gate(qa, kit, 'candidate')
root = g.source = g.qa / 'candidate'
patch = HERE.parents[1] / 'source.patch'
spec = patch.with_name('BASE.json')
meta = json.loads(spec.read_bytes())
assert meta['base'] == BASE and meta['candidate_patch'] == PATCH == sha(patch)
assert json.loads((HERE/'clean/result.json').read_bytes())['ok']
before = json.loads((HERE/'base/manifest.json').read_bytes())
after = before.copy()
for name, data in meta['files'].items():
    assert before.get(name) == data['base']
    after[name] = data['new']
save(g.logs / 'expected-delta.json', delta(before, after))
g.status(archive_manifest=sha(HERE/'base/manifest.json'), base=BASE, spec=sha(spec), patch=PATCH,
         pinned_wheel=sha256, source_date_epoch=meta['source_date_epoch'])
entries = []
g.run('git-version', ['git', '--version'])
for step in ('apply', 'reverse', 'reapply'):
    undo = step == 'reverse'
    cmd = ['git', '-c', 'core.autocrlf=false', 'apply', '--whitespace=error'] + (['-R'] if undo else [])
    g.run(step + '-check', [*cmd, '--check', patch], cwd=root)
    g.run(step, [*cmd, patch], cwd=root)
    actual = inventory(root)
    differences = delta(before if undo else after, actual)
    save(g.logs/f'{step}-unexpected.json', differences)
    assert not differences
    report = json.loads(g.run(step + '-gate', [*ISO, g.kit/'tools/check_273.py', '--repo',
                                              root, '--stage', 'after'], int(undo)))
    assert report['version_match'] != undo and report['checks'] == 216
    assert (report['failures'], report['choice_changes']) == ((24, 8) if undo else (0, 0))
    assert report['legacy_272']['passed'] == 14
    entries.append(dict(step=step, total_files=len(actual), differences=0, exit=report['exit_code'],
                        incorrect=report['failures'], version=report['version']))
    g.status(roundtrip=entries)
assert [x['exit'] for x in entries] == [0, 1, 0]
assert sha(patch) == PATCH
save(g.logs/'manifest.json', actual)
g.status(candidate_manifest=sha(g.logs/'manifest.json'))
tree = g.qa/'w273'


def validate():
    g.run('unpack', [*ISO, '-m', 'zipfile', '-e', wheel, tree])
    a = g.matrix('repo', root, baseline=False)
    b = g.matrix('wheel', tree, baseline=False)
    assert a == b


with ThreadPoolExecutor(max_workers=2) as pool:
    checked = pool.submit(validate)
    accepted = g.accept(wheel, 'after')
    checked.result()
assert not delta(after, inventory(root))
g.status(source_equals_wheel=True, accept=True, record=accepted['wheel']['record'])
g.run('rebuild', [sys.executable, '-B', '-X', 'utf8', '-m', 'build', '--no-isolation', '--wheel',
                  '--outdir', g.qa/'rebuild'], cwd=root,
      env=dict(g.env, SOURCE_DATE_EPOCH=str(meta['source_date_epoch'])))
new = g.qa/'rebuild'/wheel.name
g.status(rebuilt_wheel=sha(new))
with zipfile.ZipFile(wheel) as a, zipfile.ZipFile(new) as b:
    diff = [k for k in sorted(set(a.namelist()) | set(b.namelist()))
            if k not in a.namelist() or k not in b.namelist() or a.read(k) != b.read(k)]
    save(g.logs/'rebuilt-entry-differences.json', diff)
    assert not diff
assert sha(new) == sha256 == sha(wheel)
assert all(sha(root/n) == dig for n, dig in after.items())
g.status(ok=True, byte_identical=True)
