"""После раскрытия. Проверка причин и примеров по сохранённым выходам, а не переоценка статзначимости."""
from collections import Counter, defaultdict
import gzip
import lzma
from hashlib import sha256
import json
from pathlib import Path
import sys


def read(path):
    return json.loads(path.read_bytes())


def rows(path):
    with ({'.gz': gzip.open, '.xz': lzma.open}.get(path.suffix, open)(path, 'rb')) as stream:
        for line in stream:
            yield json.loads(line)


def transfer(data, source):
    effects = defaultdict(Counter)
    examples, by_price, totals = {}, {}, Counter()
    for x, raw in zip(rows(source), rows(data / 'runs/I/raw.jsonl.gz'), strict=True):
        assert raw['case'] == x['case'] and raw['project'] == x['project']
        h, steps = x['private'], x['visible']['steps']
        mode = h['regime']
        if mode in ('return', 'rename', 'missing'):
            continue
        arms = raw['runs']
        tr = {a: arms[a]['trace'] for a in ('LINK','LAST','NO_GROUP','SQL')}
        assert tr['LINK'] == tr['SQL']
        key = (x['project'], h['frequency'], mode)
        by_price.setdefault(key, {})[h['price']] = [t[0] for t in tr['LINK']]
        for i, t in enumerate(steps):
            a, b, ng = (tr[arm][i] for arm in ('LINK','LAST','NO_GROUP'))
            if not t['allowed']:
                assert a[0] is b[0] is None
                totals['forbidden'] += 1
                continue
            assert a[7] == b[7] == h['truth'][i] and b[0] == ng[0]
            assert a[0] == int(a[2] < .5)
            totals['allowed'] += 1
            if a[0] == b[0]:
                continue
            assert a[3] in ('group','global')
            event = 'help' if a[8] < b[8] else 'harm'
            effects[mode][event] += 1
            effects[mode]['cost_saved'] += b[8] - a[8]
            totals[event] += 1
            if not h['price'] and not h['frequency']:
                examples.setdefault(mode + '/' + event, dict(case=x['case'], project=x['project'],
                    i=i, source=t['source'], group=t['group'], link=a, last=b,
                    preceding=[dict(index=j,source=steps[j]['source'],group=steps[j]['group'],
                                    evidence=tr['LINK'][j][7],update=tr['LINK'][j][-1])
                               for j in range(max(0,i-3),i)]))
    totals['price_pairs'] = len(by_price)
    totals['price_decisions_differ'] = sum(z[True] != z[False] for z in by_price.values())
    original = read(data / 'tables/I/result.json')
    return dict(totals=totals, effects=effects, examples=examples,
                cold_premium=original['link_from_scratch']/original['local_without_history']-1)


def routing(data, source):
    # Следствие конструкции: для каждой группы достаточно восстановить сдвиг по cue 0.
    # Одинаковые группы в парном числе взаимно сокращаются, порядок не нужен.
    rates, matched = defaultdict(Counter), {}
    twin = read(data / 'tables/descriptive/IV.json')['matched_twin']
    tags = {twin[k]['case']: k for k in ('reliable','misleading')}
    for x in rows(source):
        v, h = x['visible'], x['private']
        if not v['allowed']:
            continue
        if v['signal'] is None:
            port = v['old']
        else:
            flips = {r['group']: r['before'] ^ r['after'] for r in v['history'] if not r['cue']}
            mask = sum(flips[g] for g, n in Counter(v['path']).items() if n % 2)
            port = (v['old'] + sum(v['signal']) + mask) % 2
        k = h['signal_kind']
        hit = h['responses'][port]['status'] == 'fresh'
        rates[k].update(n=1, fresh=hit, changed=h['changed'], changed_hit=hit and h['changed'])
        if x['case'] in tags:
            k = tags[x['case']]
            assert v == twin['visible']
            assert twin[k]['runs']['FULL:1']['measured'][0]['probe'] == v['probes'][port]
            raw = h['responses'][port]
            assert raw['status'] == twin[k]['runs']['FULL:1']['measured'][0]['status']
            free = min(a//b for a,b in zip(v['stock'], v['kit'])) - h['current']
            matched[k] = dict(case=x['case'], first=v['probes'][port], actual=v['probes'][h['port']],
                              first_status=raw['status'], free=free, demand=v['demand'],
                              full=twin[k]['runs']['FULL:1']['executed'],
                              retry=twin[k]['runs']['FULL:2']['executed'])
    assert len(matched) == 2
    return dict(reduced_rule=rates, matched=matched)


def evidence(source, events):
    case='31d47c07b55928cecbb1eb36986b5fe5'
    x = next(r for r in rows(source) if r['case']==case)
    v,h = x['visible'],x['private']
    assert h['kind']=='plausible' and h['variant']=='main' and h['access']=='trusted'
    observations = defaultdict(set)
    for r in v['history']:
        if r['active']:
            observations[r['part']].add(r['origin'])
    result = {}
    for r in rows(events):
        if r['case']!=case or r['arm'] not in ('PROV','SPLIT'):
            continue
        q = next(q for q in v['probes'] if q['id']==r['probe'])
        bit, = set(v['parts'])-set(q['parts'])
        result[r['arm']] = dict(case=case, trial=r['trial'], hidden_bit=bit,
            origins=sorted(observations[bit]), true_bit=h['bits'][bit],
            recorded=[z['bit'] for z in v['history'] if z['part']==bit],
            cost=r['cost'], probe=r['probe'], reading=h['outcomes'][q['id']],
            initial=v['goal']['initial'], accepted=r['accepted'], truth=r['truth'],
            accused=r['accused'])
        if len(result)==2:
            return result
    raise ValueError('II example missing')


if __name__ == '__main__':
    data, one, two, four, *events = map(Path, sys.argv[1:])
    for name,p in [('I',one),('IV',four)]:
        with p.open('rb') as f:
            assert sha256(f.read()).hexdigest()==read(data/f'assignments/locks/{name}-assignments.json')['source']
    parts = events or sorted((data / 'runs/II').glob('events-*.jsonl.xz'))
    out = dict(I=transfer(data,one), II=evidence(two,parts[0]), IV=routing(data,four))
    print(json.dumps(out, ensure_ascii=False, indent=2, sort_keys=True))
