"""Проверка одиночного запуска каждого диалекта с расхождением в широком тесте."""
import argparse
from pathlib import Path
import sys
import time

if __name__ == '__main__':
    sys.path[:0] = [str(Path.cwd() / 'analysis'), str(Path.cwd() / 'lab')]

from dialect_local import CHECKS, parse_output
from dialect_scope import PLAN, REG, HEX, FAIL, merge, report as original_report
from facts import check, data, digest, emit, filehash, load, rows, sha

FOCUS = {11: ['bigquery', 'snowflake', 'teradata'], 27: ['postgres', 'redshift']}
OUT = 'export/hist02/dialect-first.jsonl'
CODES = FAIL | {'ok', 'init_order'}
EXTRA = """        if str(exc).startswith('Could not insert [<Ref: QualifyClauseSegment [opt]>] in copy of ') and str(exc).endswith('. <Ref: OrderByClauseSegment [opt]> not Found.'):
            return 'init_order'
"""


def program(name, names):
    check(name in names and names == sorted(set(names)), 'not a registered dialect')
    code = CHECKS.replace('        repeated=', EXTRA+'        repeated=')
    code = code.replace('sorted(dialects)==sorted(_dialect_lookup)', repr(names)+'==sorted(_dialect_lookup)')
    return ("dialects="+repr([name])+"\n"+code).encode()


def jobs(root):
    by_step = {r['step']: r['dialects'] for r in rows(root / REG)}
    for parent in rows(root / PLAN):
        t = parent['source']['step']
        if t not in FOCUS or parent['reverse']:
            continue
        for name in FOCUS[t]:
            code = program(name, by_step[t])
            for repeat in (1, 2):
                job = dict(parent=digest(parent), dialect=name, repeat=repeat, script=sha(code))
                yield parent['source'], job, code


def value(row, job):
    check(set(row) == {'job','payload','response','status','results','matches','duration_ms','start_ms','digest'}
          and row['job'] == job and all(HEX.fullmatch(row[k]) for k in ('payload','response'))
          and row['digest'] == digest({k:v for k,v in row.items() if k != 'digest'})
          and type(row['duration_ms']) is int and row['duration_ms'] >= 0
          and type(row['start_ms']) is int and row['start_ms'] > 0, 'unbound isolated trial')
    if row['status'] == 'measured':
        check(type(row['matches']) is bool and type(row['results']) is list and
              len(row['results']) == 1 and row['results'][0] in CODES, 'invalid single result')
        return row['results'][0] if row['matches'] else 'unavailable'
    check(row['status'] in {'timeout','process','unavailable'} and row['results'] is None
          and row['matches'] is None, 'invalid single failure')
    return 'unavailable'


def compare(first, second, before, input_result, reference):
    now = merge(first, second)
    simple = 'init' if now == 'init_order' else now
    if input_result != 'ok' or reference != 'ok' or now in ('unstable', 'unavailable'):
        return now, 'unknown'
    return now, 'same' if simple == before else 'different'


def report(root, original):
    previous = {(q['step'], q['arm']): q for q in original if q['step'] in FOCUS}
    check({t:sorted({k for (s,_), q in previous.items() if t == s for k in q['changed']})
           for t in FOCUS} == FOCUS, 'different target selection')
    observed = {}
    flat = rows(root / OUT)
    check(len({digest(r['job']) for r in flat}) == len(flat) == 60, 'single coverage')
    for (source, job, _), item in zip(jobs(root), flat, strict=True):
        key = source['step'], job['dialect'], source['arm']
        observed.setdefault(key, []).append(value(item, job))
    cells = []
    for t, dialects in FOCUS.items():
        for name in dialects:
            init, ref = [merge(*observed[t,name,a]) for a in ('input','reference')]
            for a in 'ABCD':
                r = previous[t,a]
                before = r['changed'].get(name, r['unknown'].get(name, 'ok'))
                pair = observed[t,name,a]
                now, label = compare(*pair, before, init, ref)
                cells.append(dict(step=t, arm=a, id=r['id'], dialect=name, original=before,
                                  input=init, reference=ref, attempts=pair, single=now, comparison=label))
    return dict(calls=len(flat), duration_ms=sum(x['duration_ms'] for x in flat),
                stable=sum(x['comparison']=='same' for x in cells),
                reproduced=sum(x['comparison']=='same' and x['original'] in FAIL for x in cells),
                unknown=sum(x['comparison']=='unknown' for x in cells), cells=cells)


def main(execute):
    from common import durable
    from dialect_local import kit, inventory, tasks
    root = Path.cwd().resolve()
    for gate in ('dialect-done','dialect-first-plan'):
        for k, sig in load(root / 'journal' / (gate+'.json'))['frozen_files'].items():
            check(filehash(root / k) == sig, 'changed single input '+k)
    bridge, _ = kit()
    cards = {r['step']:r for r in rows(root / 'export/hist02/cards.jsonl') if not r['slot']}
    spec = inventory(bridge, cards)
    check(emit(spec) == (root / REG).read_bytes(), 'wrong registry')
    cache = root / 'work/dialect-first'
    check(cache.resolve() == cache, 'cache location')
    if execute:
        check(not (root / OUT).exists(), 'already tested')
        cache.mkdir(exist_ok=True)
    records = []
    parents = {digest(p[0]): p for p in tasks(bridge,cards,spec)
               if p[0]['source']['step'] in FOCUS and not p[0]['reverse']}
    for source, job, code in jobs(root):
        parent, state, changes, _, _ = parents[job['parent']]
        check(parent['source'] == source, 'different state')
        f = cache / (digest(job)+'.json')
        if execute and not f.exists():
            packet = bridge._pack(state, changes, {'case/extra.py':code})
            start = time.time_ns() // 1_000_000
            clock = time.monotonic_ns()
            response = bridge._run(packet)
            item = dict(job=job, payload=sha(packet), response=digest(response),
                        duration_ms=(time.monotonic_ns()-clock)//1_000_000, start_ms=start,
                        **parse_output(response))
            item['digest'] = digest(item)
            value(item, job)
            durable(f, data(item)+b'\n')
        records.append(load(f))
        value(records[-1], job)
    if execute:
        durable(root / OUT, emit(records))
    check(emit(records) == (root / OUT).read_bytes(), 'different local observations')
    stats = report(root, original_report(root)[1])
    print({k:v for k,v in stats.items() if k != 'cells'})
    for r in stats['cells']:
        if r['single'] != 'ok' or r['comparison'] != 'same':
            print(r['step'],r['arm'],r['dialect'],r['single'],r['comparison'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute-local', action='store_true')
    main(parser.parse_args().execute_local)
