"""После раскрытия: пять последовательных подтверждений для одного и того же давнего предка."""
from facts import CHAIN, check, uniq

GROUPS=('B','C','D')
TYPES=('reuse','revised','unrelated')


def single_old(r):
    # Не приписывать пять суждений одному предку, если их было несколько.
    parents=r['predecessors']
    return len(parents)==1 and r['step']-parents[0]>10


def record(x):
    fields=x['expert_chain']
    check(set(fields)==set(CHAIN) and all(v is None or type(v) is int and v in (0,1)
                                         for v in fields.values()),'Неверный тип экспертного признака')
    lower=upper=0
    for j,key in enumerate(CHAIN):
        v=fields[key]
        lower+=int(lower==j and v==1)
        upper+=int(upper==j and v!=0)
    return dict(id=x['id'],step=x['step'],slot=x['slot'],arm=x['arm'],role=x['role'],
                stratum=x['stratum'],source=x['predecessors'][0],completed=lower,
                possible=upper,accepted=x['accepted'])


def totals(r):
    low=[sum(j<=x['completed'] for x in r) for j in range(1,len(CHAIN)+1)]
    high=[sum(j<=x['possible'] for x in r) for j in range(1,len(CHAIN)+1)]
    accepted=sum(x['accepted'] for x in r if x['completed']==len(CHAIN))
    return dict(n=len(r),low=low,high=high,accepted_and_complete=accepted)


def summarize(chains):
    inputs=[r for r in chains if r['role'] in ('main','probe') and r['arm'] in GROUPS]
    uniq(inputs)
    coverage=[record(r) for r in inputs if single_old(r)]
    summaries=[]
    for role in ('main','probe'):
        coordinates=None
        for arm in GROUPS:
            group=[x for x in coverage if x['role']==role and x['arm']==arm]
            points={(x['step'],x['slot'],x['source'],x['stratum']) for x in group}
            check(len(points)==len(group) and (coordinates is None or coordinates==points),
                  'Разные ранние основания в сравниваемых ветвях')
            coordinates=points
            check(all(r['stratum'] in TYPES for r in group),'Нет связи у новой задачи')
            summaries.append(dict(role=role,arm=arm,all=totals(group),
                related=totals([r for r in group if r['stratum']!='unrelated']),
                strata={s:totals([r for r in group if r['stratum']==s]) for s in TYPES}))
    return dict(unit='one task, one predecessor more than ten steps earlier',
                components=list(CHAIN),posthoc=True,causal=False,excluded=len(inputs)-len(coverage),
                rows=coverage,by_group=summaries)
