"""Пересчёт на связях с отдельно проверенной различающей способностью."""
from compatibility import coordinate
from facts import check,digest
from paired_preservation import summarize


def matrix(checks):
    rows=checks['cases']
    out=[]
    for group in ('reuse','revised','unrelated','all'):
        selected=[x for x in rows if x['old'] and (group=='all' or x['stratum']==group)]
        verified=[v for v in selected if v['result']=='discriminates']
        changed=[v for v in verified if not v['source_transition']['all_same']]
        out.append(dict(group=group,links=len(selected),both=sum(x['both'] for x in selected),
             eligible=sum(x['current'] for x in selected),
             transferred=sum(x['transfer']=='transferred' for x in selected),discriminating=len(verified),
             changed=len(changed),origins=len({v['source'] for v in changed})))
    check(sum(v['links'] for v in out[:-1])==out[-1]['links'],'wrong strata')
    return out


def subset(checks,baseline):
    selected={coordinate(e):e for e in checks['cases'] if e['result']=='discriminates'}
    check(len(selected)==checks['by_group']['all']['outcome:discriminates'] and
          all(e['both'] and e['current'] and e['negative']=='mismatch' for e in selected.values()),
          'wrong negative controls')
    rows=[r for r in baseline['observations'] if coordinate(r) in selected]
    check(all(r['old']==selected[coordinate(r)]['old'] for r in rows),'wrong dependency age')
    return dict(controlled=digest(checks),parent=digest(baseline),summary=summarize(rows),
                ids=[r['id'] for r in rows],selection='confirmed discrimination; not primary')
