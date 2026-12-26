"""Reconcile raw files from the independent release checks. Does not modify evidence."""
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gates import BASE, HERE, OLD, delta, sha

PATCH = '21f3b31d82cdc5f2075f5752bcf52dfd455320538368667892c0cb54b745a7e6'
WHEEL = '49751b101313822f3d13fba414856cf76796d53bd3323c16955d5b293d94502b'
dirs = ('base', 'clean', 'candidate', 'install-verified-272', 'install-verified-273', 'optional-old', 'optional-new', 'profile3')


def read(name):
    return json.loads((HERE/name).read_bytes())


def command(name):
    record = read(name + '.command.json')
    for key in ('stdout', 'stderr'):
        p = HERE/f'{name}.{key}'
        assert record[key] == dict(bytes=p.stat().st_size, sha256=sha(p)), (p, key)
    assert record['exit'] == record['expected'], name
    return record['exit']


def installed(label, prefix, reference):
    result = read(label+'/result.json')
    assert result['standalone'] and result['wheel_sha256'] == reference
    assert read(label+'/import.stdout')['distributions'] == ['continuum-next']
    assert read(label+'/mcp-import.stdout')['packages']['mcp'] == '2.3.0'
    assert read(label+'/modules.json') == read(f'install-{prefix}/modules.json')
    for runner in ('check', 'extra'):
        data = read(label+'/'+runner+'.stdout')
        assert data == read(f'install-{prefix}/{runner}.stdout') and data['ok']
    files = read(('candidate' if prefix == 'new' else 'base') + '/manifest.json')
    assert read(label+'/modules.json') == {n.removeprefix('continuum_next/'): digest for n, digest in files.items()
                                           if n.startswith('continuum_next/') and n.endswith('.py')}


def interfaces():
    log = HERE/'profile3'
    sizes, blocked = [], []
    for path in sorted(log.glob('*.json')):
        data = json.loads(path.read_bytes())
        if 'mcp' not in data:
            continue
        if data['mcp']['error']:
            assert data['exit'] == 2 and 'snapshot' in data['api_error']
            assert 'snapshot' in str(data['mcp']['text']) and 'snapshot' in path.with_suffix('.stderr').read_text('utf-8')
            blocked.append(path.stem)
            continue
        content = data['mcp']['content']
        assert data['exit'] == 0 and content == json.loads(path.with_suffix('.stdout').read_bytes())
        raw = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
        assert len(raw) == data['bytes'] <= 24576
        assert hashlib.sha256(raw).hexdigest() == data['api_sha256']
        sizes.append(len(raw))
    result = read('profile3/result.json')
    assert len(sizes) == result['total_pages'] == 26 and max(sizes) == result['max_bytes']
    assert set(blocked) == {'upgrade-'+k+s for k in ('donor','watch','limit','map') for s in ('','-stamp')}
    seed, upgrade, again, restore = [read(f'profile3/{k}.stdout') for k in ('seed','upgrade','old-reader','restore')]
    assert seed['after'] == upgrade['before'] and upgrade['after'] == again['before']
    assert again['completion'] == 'verified' and again['added'] == upgrade['added']
    assert all(seed['before'][key] == restore['after'][key] for key in ('logical','audit','ddl_sha256'))
    assert seed['before']['schema'][0] == restore['after']['schema'][0] == 3
    for goal in ('note_rank', 'score', 'one_probe'):
        assert seed[goal] == restore[goal]
        assert seed[goal]['snapshot'] == upgrade[goal]['snapshot']
        assert seed[goal]['stats']['scan.b'] == [1, 1, '2/3']
        assert upgrade[goal]['stats']['scan.b'] == [0, 0, '1/2']
        assert upgrade[goal]['alias'] == 'conflicting_observations' and upgrade[goal]['choice'] == 'scan.a'
    assert upgrade['withdrawn'] == again['note_rank']
    assert upgrade['withdrawn']['snapshot'] != upgrade['note_rank']['snapshot']
    assert upgrade['withdrawn']['head'] == upgrade['note_rank']['head']
    return dict(pages=len(sizes), bytes_max=max(sizes), rejected=blocked, backup=result['backup'],
                original=seed['before'], restored=restore['after'], new_data=again['after'])


def acceptance():
    assert sha(HERE.parents[1]/'source.patch') == PATCH
    before, after = [read(f'{mode}/manifest.json') for mode in ('base', 'candidate')]
    spec = read('../../BASE.json')
    assert spec['base'] == BASE and spec['candidate_patch'] == PATCH
    assert delta(before, after) == {name: (x['base'], x['new']) for name, x in spec['files'].items()}
    report = read('candidate/result.json')
    assert report['pinned_wheel'] == report['rebuilt_wheel'] == WHEEL
    assert report['candidate_manifest'] == sha(HERE/'candidate/manifest.json')
    assert report['archive_manifest'] == sha(HERE/'base/manifest.json')
    assert report['record'] and report['byte_identical'] and report['source_equals_wheel']
    assert read('base/result.json')['saved_evidence_matches'] == 8
    sequence = [command(k) for k in ('clean/repo-check-after', 'candidate/apply-gate',
                                      'candidate/reverse-gate', 'candidate/reapply-gate')]
    assert sequence == [1, 0, 1, 0]
    for mode, stage, wheel in [('base', 'before', OLD), ('candidate', 'after', WHEEL)]:
        item = read(f'{mode}/accept-{stage}.stdout')
        assert item['ok'] and item['wheel']['sha256'] == wheel and item['wheel']['record']
        assert item['wheel']['modules'] == 50 and item['wheel']['files'] == 56
        for target in ('source', 'wheel_tree'):
            x = item[target]
            assert x['pairwise'] == dict(total=248, differences=[]) and x['edges'] == 336
            assert x['mapping']['checks'] == 216 and x['original'] == 14 and x['mirror']['checks'] == 72
            assert x['mapping']['failures'] == (24 if stage == 'before' else 0)
            assert x['mirror']['foreign_miss_votes'] == (12 if stage == 'before' else 0)
            assert 'differences = [] skipped = []' in x['legacy']
            assert 'openapi | correct 140/140 | verified 110 | blocked 30' in x['legacy']
            c = x['compatibility']
            assert c['F1_F2_F3'] and c['old_calls'] == 1280 and c['snapshots'] == 160 and not c['differences']
    installed('install-verified-272', 'old', OLD)
    installed('install-verified-273', 'new', WHEEL)
    return dict(base=BASE, source_manifest=report['candidate_manifest'], patch=PATCH, rebuilt_wheel=WHEEL,
                inventory=[len(before),len(after)], files_changed=len(spec['files']), sequence=sequence)


def main():
    assert __debug__
    for name in dirs:
        assert read(name+'/result.json')['ok'], name
    checked = 0
    for name in dirs:
        for path in (HERE/name).glob('*.command.json'):
            command(path.relative_to(HERE).as_posix().removesuffix('.command.json'))
            checked += 1
    print(json.dumps(dict(verdict='ACCEPT', commands=checked, interfaces=interfaces(),
                          acceptance=acceptance()), indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
