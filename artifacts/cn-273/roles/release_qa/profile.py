"""Installed-client probe for partial bindings on a synthetic 2.7.2 profile."""
import asyncio
from contextlib import closing
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

import continuum_next as cn
from continuum_next.ledger import canonical

stage, kit, logs = sys.argv[1:]
logs = Path(logs)
prefix = Path(sys.prefix).resolve()
cli = prefix/'Scripts/continuum-next.exe'
expected = '2.7.3' if stage == 'upgrade' else '2.7.2'
assert cn.__version__ == expected == version('continuum-next')
assert Path(cn.__file__).resolve().is_relative_to(prefix) and cli.is_file()
assert not (Path.cwd()/'continuum_next').exists()
sys.path.insert(0, str(Path(kit)/'review272'))
sys.path.insert(0, str(Path(kit)/'review272/tools'))
from alias_probe import TARGET, negative, positive, start
from check_272 import reject_finish, snapshot

watch = Path.cwd()/'watch.json'
sensor = Path.cwd()/'signal'
path = Path.cwd()/('work.db' if stage in ('upgrade', 'old-reader') else stage + '.db')
opts = ['--db', str(path), '--actor', 'reviewer', '--strict', '--watch', str(watch)]
claims = ['a', 'b']
ids = ['trial.1', *(f'padding.{n}' for n in range(64)), 'trial.2']
trace = dict(stage=stage, path=str(path), imported=cn.__file__, version=expected, pages=[], rejected=[])


def link(task, plan):
    return dict(task_id=task, experiment=plan, method='read.b', hit=['yes'], miss=['no'])


def seed():
    first = positive('b', '1', 'scan.b', 'yes')
    second = positive('a', '2', 'alias', 'no')
    foreign = negative('a', 'stage')
    local = positive('b', 'local', 'scan.b', 'yes')
    sources = []
    # In strict watch mode each relevant observation needs a monitored measurement.
    for proof, name, value in [(first[0], 'signal', b'yes'), (second[0], 'alias', b'no'),
                               (foreign, 'foreign', b'other'), (local[0], 'local', b'yes')]:
        Path(name).write_bytes(value)
        proof.pop('version')
        proof['sha256'] = sha256(value).hexdigest()
        sources.append(dict(kind='file', path=name, source=proof['source'], conditions=proof['conditions']))
    Path('local.json').write_bytes(canonical(local).encode())
    watch.write_bytes(canonical(dict(workspace='lab', sources=sources)).encode())
    db = cn.Store(path, actor='reviewer', strict=True, watch=watch)
    task, old = start(db, 'current'), start(db, 'past')
    links = [link(k, 'scan.b') for k in (task, old)]
    policy = dict(workspace='lab', task_id=task, scope='service', bindings=links, **TARGET)
    Path('policy.json').write_bytes(canonical(policy).encode())
    # The unbound alias, not a filler, must be beyond page one.
    batches = [first, *[[dict(first[1], id=f'padding.{i}') for i in range(n, n+16)]
                         for n in range(0, 64, 16)], second + [foreign]]
    for rev, items in enumerate(batches, 3):
        db.checkpoint_task(old, 'Report', 'Measured', expected_revision=rev, release=False, entries=items)
    assert db.get_task(old)['revision'] == 9
    db.backup(Path.cwd()/'backup.db')


def state(db):
    with closing(sqlite3.connect(path)) as con:
        assert con.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
        assert not con.execute('PRAGMA foreign_key_check').fetchall()
        schema = [con.execute(f'PRAGMA {k}').fetchone()[0] for k in ('user_version', 'schema_version')]
        ddl = con.execute('SELECT type, name, tbl_name, sql FROM sqlite_schema ORDER BY type, name').fetchall()
    return dict(logical=snapshot(path).hex(), audit=db.audit(), schema=schema,
                ddl_sha256=sha256(canonical(ddl).encode()).hexdigest())


def summary(first, rows, goal, defect):
    assert [r['attempt'] for r in rows] == ids
    assert [r['order'] for r in rows] == list(range(len(ids)))
    assert not first['verified'] and first['remaining_hypotheses'] == claims and not first['excluded_hypotheses']
    assert first['reason'] == 'ranked'
    choice = 'scan.b' if defect and goal == 'note_rank' else 'scan.a'
    assert first['recommended'] == choice, first
    assert first['history_effect'] == dict(without_attempts='scan.a', choice_changed=choice == 'scan.b',
                                           excluded_by_attempts=[], skipped_as_repeat=[])
    stats = {r['id']: (r['hits'], r['sources'], r['estimate']) for r in first['ranked']}
    assert stats == {'scan.a': (0, 0, '1/2'), 'scan.b': (1, 1, '2/3') if defect else (0, 0, '1/2')}, stats
    if defect:
        assert [r['reason'] for r in rows] == ['duplicate_source']*64 + ['counted', 'conflicting_evidence']
        assert [r['attempt'] for r in rows if r['used']] == ['padding.63']
    else:
        assert all(not r['used'] and r['reason'] == 'conflicting_observations' for r in rows)
    return dict(choice=choice, stats=stats, observations=len(rows), snapshot=first['snapshot'],
                history_effect=first['history_effect'], alias=rows[-1]['reason'], head=first['head'])


async def compare(client, db, task, options, tag, *, reject=False):
    policy_file = Path.cwd()/'cli-policy.json'
    policy_file.write_bytes(canonical(options['policy']).encode())
    cmd = [str(cli), *opts, '--json', 'recommend', task, '--compare-history', '--policy', str(policy_file)]
    for key in ('version', 'conditions', 'objective', 'max_cost', 'snapshot', 'offset'):
        if key in options:
            cmd.extend(['--'+key.replace('_', '-'), str(options[key])])
    start_ns = time.time_ns()
    run = await asyncio.to_thread(subprocess.run, cmd, capture_output=True, timeout=180)
    name = f'{stage}-{tag}'
    (logs/f'{name}.stdout').write_bytes(run.stdout)
    (logs/f'{name}.stderr').write_bytes(run.stderr)
    args = dict(task_id=task, **options)
    response = await client.call_tool('continuum_recommend', args)
    ledger = dict(cmd=cmd, cwd=str(Path.cwd()), start_utc_ns=start_ns, end_utc_ns=time.time_ns(),
                  exit=run.returncode, mcp=dict(tool='continuum_recommend', args=args,
                  error=response.is_error, content=response.structured_content))
    if reject:
        try:
            db.recommend(task, **options)
        except ValueError as exc:
            ledger['api_error'] = str(exc)
        else:
            raise AssertionError('stale snapshot accepted')
        ledger['mcp']['text'] = [str(x) for x in response.content]
        (logs/f'{name}.json').write_bytes(canonical(ledger).encode() + b'\n')
        assert run.returncode in (2, 3) and response.is_error and 'snapshot' in ledger['api_error']
        trace['rejected'].append(tag)
        return
    page = db.recommend(task, **options)
    raw = canonical(page).encode()
    ledger.update(api_sha256=sha256(raw).hexdigest(), bytes=len(raw))
    (logs/f'{name}.json').write_bytes(canonical(ledger).encode() + b'\n')
    assert run.returncode == 0 and not response.is_error and response.structured_content == page == json.loads(run.stdout)
    assert len(raw) <= 24576
    trace['pages'].append(dict(tag=tag, bytes=len(raw), sha256=ledger['api_sha256']))
    return page


async def read(db, policy, task, old):
    from mcp import Client, StdioServerParameters
    defect = stage in ('seed', 'restore')
    params = StdioServerParameters(command=str(cli), args=[*opts, 'serve'], env=dict(os.environ))
    trace['mcp_server'] = [str(cli), *opts, 'serve']
    async with Client(params, mode='legacy', read_timeout_seconds=180) as client:
        for goal in ('score', 'one_probe', 'note_rank'):
            settings = dict(**TARGET, objective=goal, compare_history=True, policy=policy)
            page = first = await compare(client, db, task, settings, goal + '-0')
            assert first['next_offset'] and 'trial.2' not in [r['attempt'] for r in page['observations']]
            rows = list(first['observations'])
            while page['next_offset'] is not None:
                offset = page['next_offset']
                assert offset > page['offset']
                page = await compare(client, db, task, dict(settings, offset=offset, snapshot=first['snapshot']),
                                     f'{goal}-{offset}')
                assert page['snapshot'] == first['snapshot'] and page['recommended'] == first['recommended']
                rows.extend(page['observations'])
            trace[goal] = summary(first, rows, goal, defect)
        if stage != 'upgrade':
            return
        assert state(db) == trace['before']
        resume = dict(settings, snapshot=first['snapshot'], offset=first['next_offset'])
        async def stale(query, name):
            only_stamp = dict(query)
            only_stamp.pop('offset')
            await compare(client, db, task, only_stamp, name + '-stamp', reject=True)
            await compare(client, db, task, query, name, reject=True)

        changed = dict(policy, bindings=[*policy['bindings'], link(old, 'alias')])
        await stale(dict(resume, policy=changed), 'map')
        await stale(dict(resume, max_cost=2), 'limit')
        sensor.write_bytes(b'no')
        try:
            await stale(resume, 'watch')
        finally:
            sensor.write_bytes(b'yes')
        assert state(db) == trace['before']
        db.checkpoint_task(old, 'Report', 'Revoke foreign', expected_revision=9, release=False,
                           entries=[dict(kind='withdraw', target='extra.a', reason='foreign')])
        after_write = state(db)
        await stale(resume, 'donor')
        fresh = await compare(client, db, task, settings, 'withdrawn')
        assert fresh['snapshot'] != first['snapshot'] and fresh['head'] == first['head']
        next_page = fresh
        rows = list(fresh['observations'])
        while next_page['next_offset'] is not None:
            offset = next_page['next_offset']
            next_page = await compare(client, db, task, dict(settings, snapshot=fresh['snapshot'], offset=offset),
                                      f'withdrawn-{offset}')
            rows.extend(next_page['observations'])
        trace['withdrawn'] = summary(fresh, rows, 'note_rank', False)
        assert state(db) == after_write


def main():
    if stage == 'seed':
        assert not path.exists()
        seed()
    assert path.is_file()
    policy = json.loads(Path('policy.json').read_bytes())
    db = cn.Store(path, actor='reviewer', strict=True, watch=watch)
    trace['before'] = state(db)
    task, old = policy['task_id'], policy['bindings'][1]['task_id']
    reject_finish(db, task, 3)
    unbound = db.recommend(task, objective='note_rank', **TARGET)
    assert unbound['recommended'] == 'scan.a' and not unbound['observations']
    if stage != 'old-reader':
        a = next(c for c in db.handoff(old)['claims'] if c['id'] == 'a')
        assert a['state'] == 'contested' and a['support_sources'] == a['counter_sources'] == 1
    assert state(db) == trace['before']
    asyncio.run(read(db, policy, task, old))
    if stage == 'upgrade':
        added = start(db, 'new task')
        db.checkpoint_task(added, 'Report', 'Local', expected_revision=3, release=False,
                           entries=json.loads(Path('local.json').read_bytes()))
        done = db.finish_task(added, 'Done', expected_revision=4, conclusions=['b'], strict=True, **TARGET)
        assert done['completion'] == 'verified'
        Path('added.txt').write_text(added, encoding='utf-8')
    if stage in ('upgrade', 'old-reader'):
        added = Path('added.txt').read_text(encoding='utf-8')
        assert db.get_task(added)['completion'] == 'verified'
        assert db.select(added, ['b'], strict=True, **TARGET)['included']
        trace.update(added=added, completion='verified')
    trace['after'] = state(db)
    if stage != 'upgrade':
        assert trace['before'] == trace['after']
    else:
        assert trace['before']['schema'] == trace['after']['schema'] and trace['before'] != trace['after']
    print(json.dumps(trace, ensure_ascii=False))


if __name__ == '__main__':
    main()
