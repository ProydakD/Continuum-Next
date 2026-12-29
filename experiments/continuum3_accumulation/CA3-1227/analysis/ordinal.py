"""Границы знака на длительности и неполных счётчиках. Не меняет основной расчёт."""
from collections import Counter
from itertools import groupby
from facts import check

FIELDS=('elapsed','tokens','shadow')


def bounds(group):
    accepted=unknown=stale=unresolved=0
    known=Counter()
    gaps=Counter()
    path=[]
    for i,rec in enumerate(group,1):
        check((i,'main')==(rec['step'],rec['role']),'not a consecutive operational series')
        ok=rec['accepted']
        accepted+=ok
        unknown+=int(ok and rec['human']['critical'] is None)
        harm=rec['human']['stale']
        check(harm is None or (type(harm)is int and harm>=0),'incident counter')
        stale+=harm or 0
        unresolved+=int(harm is None)
        receipt=rec['recorded']
        for field in FIELDS:
            if field=='elapsed':
                values=[rec['elapsed']]
                check(type(values[0])is int,'missing elapsed')
            elif field=='tokens':
                values=[receipt['input'],receipt['output']]
            else:
                values=[receipt['shadow']]
            check(all(v is None or (type(v)is int and v>=0)for v in values),'resource counter')
            known[field]+=sum(v for v in values if v is not None)
            if field!='elapsed' and (not rec['completed_meter'] or None in values):gaps[field]+=1
        path.append(dict(step=i,ok=[accepted-unknown,accepted],stale=[stale,None if unresolved else stale],
                         **{key:[known[key],None if gaps[key]else known[key]]for key in FIELDS}))
    return path


def order(d,x,resource):
    """Точное решение трёх монотонных неравенств на двух интервалах."""
    cheaper=d[resource][1]is not None and d[resource][1]<x[resource][0]
    cost_fail=x[resource][1]is not None and d[resource][0]>=x[resource][1]
    solves=d['ok'][0]>=x['ok'][1]
    fewer=d['ok'][1]<x['ok'][0]
    safe=d['stale'][1]is not None and d['stale'][1]<=x['stale'][0]
    harmful=x['stale'][1]is not None and d['stale'][0]>x['stale'][1]
    states=['meets' if yes else 'fails' if no else 'unknown'
             for yes,no in ((cheaper,cost_fail),(solves,fewer),(safe,harmful))]
    verdict='fails' if 'fails'in states else 'unknown' if 'unknown'in states else 'meets'
    return dict(result=verdict,resource=states[0],quality=states[1],stale=states[2])


def assessment(path):
    blocks=[]
    reversals=[]
    passed=False
    for status,part in groupby(path,lambda r:r['result']):
        items=list(part)
        blocks.append(dict(start=items[0]['step'],end=items[-1]['step'],verdict=status))
        if status=='meets':passed=True
        if status=='fails' and passed:
            reversals.append(items[0]['step'])
            passed=False
    first=next((x['start']for x in blocks if x['verdict']=='meets'),None)
    earliest=next((x['start']for x in blocks if x['verdict']!='fails'),None)
    stable=blocks[-1]['start']if len(path)==200 and blocks[-1]['verdict']=='meets'else None
    precise=stable is not None and (len(blocks)==1 or blocks[-2]['verdict']=='fails')
    return dict(n=len(path),periods=blocks,reversals=reversals,first_assured=first,
                first_exact=bool(first and earliest==first),first_not_ruled_out=earliest,
                stable_assured=stable,stable_exact=precise,totals=dict(Counter(r['result']for r in path)),
                unresolved_to_fixed=sum(r['result']!='unknown' and r['original']=='unknown' for r in path),
                by_step=path)


def report(records,original):
    by_arm={a:sorted((s for s in records if s['role']=='main'and s['arm']==a),key=lambda r:r['step'])
            for a in 'ABCD'}
    traces={arm:bounds(group)for arm,group in by_arm.items()}
    out={}
    for control in 'ABC':
        for resource in FIELDS:
            k='D-'+control+':'+resource
            current=[]
            base=original[k]['by_step']
            n=min(len(traces['D']),len(traces[control]))
            check(n==len(base),'original horizon changed')
            for d,x,obs in zip(traces['D'][:n],traces[control][:n],base,strict=True):
                score=order(d,x,resource)
                check(obs['t']==d['step']==x['step'] and obs['ok_delta']==d['ok'][1]-x['ok'][1],'incorrect pair')
                for attr,field in (('cost_delta',resource),('stale_delta','stale')):
                    amount=None if d[field][1] is None or x[field][1]is None else d[field][0]-x[field][0]
                    check(amount==obs[attr],'coverage or sum drift')
                if obs['result']=='fails' and x['ok'][0]==x['ok'][1]:
                    check(score['result']=='fails','incorrect reversal of failure')
                if obs['result']=='meets' and d['ok'][0]==d['ok'][1]:
                    check(score['result']=='meets','incorrect reversal of acceptance')
                if all(s[k][0]==s[k][1] for s in (d,x)for k in (resource,'ok','stale')):
                    check(score['result']==obs['result'],'mismatch on known costs')
                current.append(dict(step=d['step'],original=obs['result'],**score))
            out[k]=assessment(current)
    return dict(prefixes=traces,comparisons=out)
