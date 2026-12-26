"""Independent offline QA runner; paths are explicit except for the artifact directory."""
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import os
import platform
import subprocess
import sys
import zipfile

HERE = Path(__file__).resolve().parent
BASE = 'b0741a9e134ab46352cd19805a2048eb46646940'
OLD = '59b05fc3922d02ac58be38e0426da4c409baf29576ddc74dda4a97926eafbeb3'
ISO = [sys.executable, '-I', '-S', '-B', '-X', 'utf8']
SITE = [x for x in ISO if x != '-S']


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + '\n',
                    encoding='utf-8', newline='\n')


def inventory(tree):
    return {p.relative_to(tree).as_posix(): sha(p) for p in tree.rglob('*') if p.is_file()}


def delta(a, b):
    return {k: (a.get(k), b.get(k)) for k in sorted(a.keys() | b.keys()) if a.get(k) != b.get(k)}


class Gate:
    def __init__(self, qa, kit, name):
        assert __debug__ and sys.version_info >= (3, 11)
        self.qa = Path(qa).resolve()
        self.kit = Path(kit).resolve(strict=True)
        self.source = self.qa/'src'
        self.old = self.source/'artifacts/cn-272/accepted/wheel/continuum_next-2.7.2-py3-none-any.whl'
        self.logs = HERE/name
        self.logs.mkdir(exist_ok=False)
        self.tmp = self.qa/'tmp'
        self.tmp.mkdir(exist_ok=True, parents=True)
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(('CONTINUUM', 'PYTHON', 'PIP_', 'GIT_', 'VIRTUAL_ENV'))}
        self.env.update(TEMP=str(self.tmp), TMP=str(self.tmp), TMPDIR=str(self.tmp),
                        PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', PYTHONUTF8='1',
                        PIP_NO_INDEX='1', PIP_DISABLE_PIP_VERSION_CHECK='1', PIP_NO_CACHE_DIR='1',
                        GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
        self.report = dict(start=now(), cmd=[sys.executable, *sys.orig_argv[1:]], cwd=os.getcwd(),
                           python=sys.version, platform=platform.platform(), qa=str(self.qa),
                           kit=str(self.kit), script=sha(Path(__file__)), ok=False)
        self.status()

    def status(self, **fields):
        self.report.update(fields)
        save(self.logs/'result.json', {**self.report, 'last': now()})

    def run(self, name, args, expected=0, cwd=None, *, env=None, stdin=None):
        cmd = [str(x) for x in args]
        cwd = cwd or self.qa
        record = dict(start=now(), cwd=str(cwd), cmd=cmd, expected=expected)
        print(record['start'], name, flush=True)
        p = subprocess.run(cmd, input=stdin, env=env or self.env, cwd=cwd,
                           capture_output=True, timeout=1800)
        record.update(end=now(), exit=p.returncode)
        for key in ('stdout', 'stderr'):
            path = self.logs/f'{name}.{key}'
            raw = getattr(p, key)
            path.write_bytes(raw)
            record[key] = dict(bytes=len(raw), sha256=sha(path))
        save(self.logs/f'{name}.command.json', record)
        if p.returncode != expected:
            raise RuntimeError(f'{name} exit={p.returncode}, expected={expected}: ' +
                               (p.stdout + p.stderr).decode('utf-8', 'replace')[-1800:])
        return p.stdout

    def matrix(self, label, directory, *, baseline, stages=('after',)):
        results = {}
        for stage in stages:
            expected = int(baseline and stage == 'after')
            for script, prefix in [('check', 'fix-'), ('extra', 'fix-extra-')]:
                tag = f'{label}-{script}-{stage}'
                raw = self.run(tag, [*ISO, self.kit/f'tools/{script}_273.py', '--repo',
                                     directory, '--stage', stage], expected)
                item = json.loads(raw)
                assert item['exit_code'] == expected and item['ok'] == (not expected)
                if baseline:
                    stem = 'wheel272' if label.startswith('wheel') else 'repo'
                    fixture = self.kit/f'evidence/{prefix}{stem}-{stage}.json'
                    assert item == json.loads(fixture.read_bytes()), (tag, 'saved evidence differs')
                else:
                    assert item['version'] == '2.7.3' and item['version'] == item['expected_version']
                    if script == 'check':
                        assert item['checks'] == item['passed'] == 216 and item['choice_changes'] == 0
                        old = item['legacy_272']
                        assert old['passed'] == 14 and old['blocked'] == old['transferred'] == 7
                    else:
                        assert item['checks'] == item['passed'] == 72 and item['foreign_miss_votes'] == 0
                results[script, stage] = item
        return results

    def accept(self, wheel, stage):
        raw = self.run('accept-' + stage, [*SITE, self.kit/'tools/accept.py',
                       '--repo', self.source, '--wheel', wheel, '--stage', stage])
        result = json.loads(raw)
        assert result['ok'] and result['wheel']['sha256'] == sha(wheel)
        for kind in ('source', 'wheel_tree'):
            x = result[kind]
            assert x['pairwise'] == {'total': 248, 'differences': []} and x['edges'] == 336
            c = x['compatibility']
            assert c['F1_F2_F3'] and c['snapshots'] == 160 and c['old_calls'] == 1280 and not c['differences']
        return result

    def baseline(self, archive):
        start = Path(archive).resolve(strict=True)
        assert not self.source.exists()
        with zipfile.ZipFile(start) as z:
            assert z.comment.decode() == BASE
            assert len(z.namelist()) == len(set(z.namelist())) and all(
                (self.source/k).resolve().is_relative_to(self.source) for k in z.namelist())
            z.extractall(self.source)
        assert sha(self.old) == OLD
        files = inventory(self.source)
        save(self.logs/'manifest.json', files)
        self.status(base=BASE, archive=sha(start), files=len(files), wheel=OLD,
                    manifest=sha(self.logs/'manifest.json'))
        manifest = self.kit/'SHA256SUMS'
        inputs = {k: v for v, k in [l.split('  ', 1) for l in manifest.read_text('utf-8').splitlines()]}
        assert all(sha(self.kit/k) == v for k, v in inputs.items())
        save(self.logs/'kit-inputs.json', {k: v for k, v in inputs.items() if k.startswith(
            ('tools/', 'evidence/fix-', 'review272/', 'agents/release_qa', 'FIX-', 'TEAM.', 'START.'))})
        self.status(kit_manifest=sha(manifest), kit_verified=len(inputs))
        tree = self.qa/'w272'
        self.run('unpack', [*ISO, '-m', 'zipfile', '-e', self.old, tree])
        args = dict(baseline=True, stages=('after', 'before'))
        a = self.matrix('repo', self.source, **args)
        b = self.matrix('wheel', tree, **args)
        assert a == b
        self.status(saved_evidence_matches=8, source_equals_wheel=True)
        self.run('accept-old-as-new', [*SITE, self.kit/'tools/accept.py', '--repo', self.source,
                                       '--wheel', self.old, '--stage', 'after'], 1)
        self.accept(self.old, 'before')
        assert not delta(files, inventory(self.source))
        self.status(ok=True, tree_unchanged=True)


if __name__ == '__main__':
    kit, qa, archive = sys.argv[1:]
    Gate(qa, kit, 'base').baseline(archive)
