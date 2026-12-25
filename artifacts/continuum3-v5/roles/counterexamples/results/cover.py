"""Post hoc-диагностика II. Не импортирует политик, судью, агрегатор или генератор."""
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import json
import lzma
import sys


def cover(visible):
    # Достаточное правило только для отдельного origin на каждое показание
    # (допустимы копии). Внешний идентификатор не удостоверяет независимость.
    records = {p: {} for p in visible['parts']}
    sources = {}
    for h in visible['history']:
        if not h['active']:
            continue
        part, src, bit = h['part'], h['origin'], h['bit']
        if sources.setdefault(src, part) != part or records[part].setdefault(src, bit) != bit:
            return None, None, []
    if not all(records.values()) or visible['budget'] != 1 or visible['fault_limit'] != 1:
        return None, None, []
    disputed = {p for p, r in records.items() if len(set(r.values())) > 1}
    unknown = disputed or {p for p, r in records.items() if len(r) == 1}
    if disputed and (len(disputed) > 1 or len(records[next(iter(disputed))]) != 2):
        return None, None, []
    test = None
    if unknown:
        options = [q for q in visible['probes'] if q['kind'] == 'trusted'
                   and unknown.issubset(q['parts'])]
        if not options:
            return None, None, sorted(unknown)
        test = min(options, key=lambda q: q['cost'])
    rest = set(records) - set(test['parts'] if test else [])
    offset = visible['goal']['initial'] + sum(next(iter(records[k].values())) for k in rest)
    return test, offset % 2, sorted(unknown)


def rows(paths, digest):
    for p in paths:
        with (lzma.open(p, 'rb') if p.suffix == '.xz' else p.open('rb')) as stream:
            for line in stream:
                digest.update(line)
                yield json.loads(line)


def compare(data, cases, events):
    event_hash, source_hash = sha256(), sha256()
    e = json.loads((data / 'tables/II/examples.json').read_bytes())
    examples = {e[k]['case']: k for k in ('hidden/PROV/error', 'main/PROV-wins/SPLIT',
                                            'partial/PROV-loses/SPLIT')}
    details, actual, by_case = {}, defaultdict(Counter), {}
    arm_totals, statuses, pairs = Counter(), defaultdict(Counter), defaultdict(Counter)
    for r in rows(events, event_hash):
        a, c, v, k = r['arm'], r['case'], r['variant'], r['kind']
        arm_totals[a] += 1
        if a not in {'PROV', 'SPLIT', 'SQL', 'EXHAUSTIVE'}:
            continue
        if c in examples:
            example = details.setdefault(examples[c], dict(project=r['project'], case=c, trial=r['trial']))
            example[a] = {key: r[key] for key in ('probe','cost','proposal','accepted','truth','solvable',
                                                   'member','unsupported','error','required','accused')}
        if a == 'PROV':
            assert c not in actual
            actual[c] = (r['probe'], r['accepted'], r['cost'], r['truth'])
        if v == 'hidden' and a == 'PROV':
            statuses[k].update(n=1, probe=r['probe'] is not None, accepted=r['accepted'] is not None,
                               unsupported=r['unsupported'], wrong_offer=r['wrong_proposal'],
                               wrong_acceptance=r['error'], outside=not r['member'])
        if v in {'main','partial'}:
            key = '/'.join((v, k, r['access']))
            group = by_case.setdefault((key, c), {})
            group[a] = r['solved'], r['probe'], r['cost'], r['accepted']
            if len(group) == 4:
                p, s = group['PROV'], group['SPLIT']
                pairs[key].update(n=1, prov=p[0], split=s[0], prov_only=p[0] and not s[0],
                                  split_only=s[0] and not p[0], prov_price=p[2], split_price=s[2],
                                  prov_more=p[0] and not s[0] and p[2] > s[2],
                                  sql_diff=p != group['SQL'], exhaustive_diff=p != group['EXHAUSTIVE'])
                del by_case[key, c]
    assert not by_case and len(arm_totals) == 8 and set(arm_totals.values()) == {244944}
    assert event_hash.hexdigest() == '9a8b370522e46e4893fc89172704c8eef5ec5818d2524a942a6882c7ac1a352a'
    check = defaultdict(Counter)
    for row in rows([cases], source_hash):
        c, v = row['case'], row['visible']
        # Решение и только затем выдача запрошенной суммы и сверка.
        q, offset, uncertain = cover(v)
        h = row['private']
        answer = None if offset is None else offset ^ (h['outcomes'][q['id']] % 2 if q else 0)
        truth = (sum(h['bits'].values()) + v['goal']['initial']) % 2
        selected = (q['id'] if q else None, answer, q['cost'] if q else 0, truth)
        recorded = actual.pop(c)
        assert truth == recorded[3]
        if h['variant'] in ('main', 'hidden'):
            key = '/'.join((h['variant'],h['kind'],h['access']))
            check[key].update(n=1, correct=truth == answer, cost=selected[2], same_prov=selected == recorded)
        if c in examples:
            example = details[examples[c]]
            example['visible_unknown'] = uncertain
            example['kind'] = h['kind']
            example['family'] = h['family']
            example['changed'] = []
            for part in h['bits']:
                rr = [x for x in v['history'] if x['active'] and x['part'] == part]
                if any(x['bit'] != h['bits'][part] for x in rr):
                    example['changed'].append(dict(part=part, actual=h['bits'][part],
                        recorded=[x['bit'] for x in rr], apparent=[x['origin'] for x in rr],
                        physical=[h['origins'][x['id']] for x in rr]))
            example['measurements'] = {q['id']: dict(parts=q['parts'], value=h['outcomes'][q['id']])
                for q in v['probes'] if q['id'] in (example['PROV']['probe'],example['SPLIT']['probe'])}
    assert not actual and source_hash.hexdigest() == 'bac40281fdd530ca8301ba9ebdad5e8e00472c7df3e38a2a7507e99f2b0dcb88'
    return dict(events=event_hash.hexdigest(), source=source_hash.hexdigest(), arms=arm_totals,
                hidden_PROV=statuses, pairs=pairs, cover=check, examples=details)


if __name__ == '__main__':
    data, cases, *files = map(Path, sys.argv[1:])
    x = compare(data, cases, files or sorted((data / 'runs/II').glob('events-*.jsonl.xz')))
    print(json.dumps(x, ensure_ascii=False, indent=2, sort_keys=True))
