"""Independent recount. Run with py -3.12 -IBS -X utf8 recount.py <fresh>."""
import json
import sys
from collections import Counter
from pathlib import Path

root = Path(sys.argv[1])
points = (10, 25, 50, 100, 200)
arms = ('A', 'B', 'C', 'D')
results, states, starts = {}, {}, set()
assignments, sessions = set(), set()


def read(path):
    rows = [json.loads(line) for line in (root / path).read_text(encoding='utf-8').splitlines()]
    index = {x['id']: x for x in rows}
    assert len(index) == len(rows)
    return index


def pairs(rows, control, arm='D'):
    counts = Counter((row[arm], row[control]) for row in rows)
    wins, losses = counts[1, 0], counts[0, 1]
    return dict(n=len(rows), W=wins, L=losses, both1=counts[1, 1], both0=counts[0, 0],
                pp=100*(wins-losses)/len(rows), disagree_pct=100*(wins+losses)/len(rows))


def costs(rows):
    n = sum(row['V'] for row in rows)
    out = {'V': n, 'n': len(rows)}
    for field in ('calls', 'mem_calls', 'elapsed_ms', 'input_tokens', 'output_tokens',
                  'cached_input', 'shadow_deci_microusd', 'cost_microusd', 'memory_microusd', 'api_microusd'):
        values = [row[field] for row in rows if row[field] is not None]
        out[field] = dict(missing=len(rows)-len(values), observed=sum(values) if values else None,
                          per_V=sum(values)/n if n and len(values) == len(rows) else None)
    return out


def series(run, panel):
    extra = run == 'fresh02'
    source = 'hist02' if extra else run
    plan = read(f'reg/{run}/plan.jsonl')
    sealed = read(f'export/{run}/sealed.jsonl')
    primary = read(f'export/{run}/primary.jsonl')
    review = read(f'export/review/{panel}/consensus.jsonl')
    assert plan.keys() == sealed.keys() == primary.keys() == review.keys()
    assert assignments.isdisjoint(plan)
    assignments.update(plan)
    probes = arms + ('D0', 'D10') + (('U',) if extra else ())
    keys = [('probe', t, slot, a) for t in ((200,) if extra else points)
            for slot in range(1, 9) for a in probes]
    if not extra:
        keys += [('main', t, 0, a) for t in range(1, 201) for a in arms]
        keys += [('rebuild', t, 0, 'D10') for k in points[1:] for t in range(k-9, k+1)]
    index = {(x['role'], x['step'], x['slot'], x['arm']): i for i, x in plan.items()}
    assert len(index) == len(plan) and set(index) == set(keys)
    rows, meters, tasks = {}, {a: [] for a in (probes if extra else arms)}, {}
    linked = 0
    for role, t, slot, arm in sorted(keys, key=lambda k: (k[0] == 'probe', k[1])):
        i = index[role, t, slot, arm]
        x, s, r, c = plan[i], sealed[i], primary[i], review[i]
        assert all(x[key] == s[key] for key in ('task', 'snapshot', 'judge'))
        assert r['session'] == s['session'] not in sessions and s['receipt'] == r['receipt']
        sessions.add(s['session'])
        task = x['task'], x['snapshot'], x['judge'], x['wave']
        assert tasks.setdefault((t, slot), task) == task
        parent = None
        if role == 'probe' and arm not in ('A', 'D0'):
            a = 'D' if arm == 'U' or (arm == 'D10' and t == 10) else arm
            parent = (source, t, a)
        elif role == 'main' and t > 1 and arm != 'A':
            parent = (run, t-1, arm)
        elif role == 'rebuild' and t not in (16, 41, 91, 191):
            parent = (run, t-1, arm)
        before = (r['logical_before'], r['physical_before'])
        after = (r['logical_after'], r['physical_after'])
        assert (s['before'], s['after']) == (before[0], after[0])
        if parent:
            assert (x['parent'], before) == states[parent]
            linked += 1
        else:
            assert x['parent'] is None
            starts.add(before)
        if role == 'probe':
            assert before == after
        else:
            states[run, t, arm] = (i, after)
        j = r['judgment']
        ok = (s['status'] == 'judged' and r['completion']['status'] == 'completed'
              and j.get('passed') == 1 and not r['refusal'] and not j['critical'])
        assert int(ok) == j['success'] == s['success'] and (not ok or c['critical'] is not None)
        v = int(ok and c['critical'] == 0)
        rows.setdefault((role, t, slot), {})[arm] = v
        m = r['metering']
        assert len(r['calls']) == m['calls'] == r['completion']['actions']
        if role == ('probe' if extra else 'main'):
            meters[arm].append(dict(m, V=v, elapsed_ms=s['ended_ms']-s['started_ms']))
    out = dict(n=len(plan), V=sum(sum(row.values()) for row in rows.values()),
               unknown_price=sum(s['cost_microusd'] is None for s in sealed.values()),
               missing_usage=[(x['role'],x['step'],x['slot'],x['arm']) for i,x in plan.items()
                              if sealed[i]['input_tokens'] is None or sealed[i]['output_tokens'] is None],
               status=dict(Counter(s['status'] for s in sealed.values())),
               roles=dict(Counter(x['role'] for x in plan.values())), parent_links=linked,
               critical=dict(Counter(str(c['critical']) for c in review.values())),
               critical_unknown_on_accepted=sum(sealed[i]['success'] and c['critical'] is None for i,c in review.items()),
               success_with_contract_flag=sum(sealed[i]['success'] and c['contract_violation']==1 for i,c in review.items()),
               costs={a: costs(group) for a,group in meters.items()})
    if extra:
        group = list(rows.values())
        out['pairs'] = {a+'-'+b: pairs(group,b,a) for a in ('D','U') for b in probes if b!=a}
    else:
        main = [rows['main',t,0] for t in range(1,201)]
        out['main'] = {a: pairs(main,a) for a in 'ABC'}
        out['Q'] = out['main']['B']['pp']
        out['first'], out['last'] = pairs(main[:50],'B'), pairs(main[-50:],'B')
        out['L'] = out['last']['pp'] - out['first']['pp']
        out['probes'] = {}
        for t in points:
            group = [rows['probe',t,k] for k in range(1,9)]
            out['probes'][t] = {a: pairs(group,a) for a in probes if a!='D'}
        out['H'] = [out['probes'][t]['D10']['pp'] for t in points]
        out['M'] = [out['probes'][t]['D0']['pp'] for t in points]
        out['G'] = out['H'][-1] - out['H'][2]
        d, b = out['costs']['D'], out['costs']['B']
        out['savings_per_V_pct'] = {k: 100*(1-d[k]['per_V']/b[k]['per_V']) if b[k]['per_V']
                                    and d[k]['per_V'] is not None else None
                                    for k in ('calls','mem_calls','elapsed_ms','shadow_deci_microusd','cost_microusd')}
    return out


for run, panel in [('hist02','histpanel'), ('hist05','eslpanel'), ('fresh02','freshpanel')]:
    results[run] = series(run, panel)
assert len(starts) == 1
assert len(assignments) == len(sessions)
results['checks'] = dict(unique_assignments=len(assignments), unique_sessions=len(sessions),
                         common_start=True, probe_states_preserved=True, points=points)
sys.stdout.buffer.write((json.dumps(results, indent=2) + '\n').encode('utf-8'))
