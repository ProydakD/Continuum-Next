"""Описательный расчёт: всегда пара на одном задании; услуги и контрольные ветви отдельно."""
from collections import Counter,defaultdict
from itertools import groupby
import json
import math
from pathlib import Path
import statistics
import sys
import random

from facts import (CHAIN,K,STRATA,MONEY_SCALE,RISK,check,data,digest,emit,filehash,
                   load,norm,read_run,rows,sha,uniq)

MAIN=('A','B','C','D')
CONDITIONS=MAIN+('D0','D10')
PAIR_MAIN=(('D','A'),('D','B'),('D','C'),('B','A'),('C','A'),('C','B'))
PAIR_PROBE=PAIR_MAIN+(('D','D0'),('D','D10'),('D10','D0'),('D0','A'))
BOUNDS=((1,10),(11,25),(26,50),(51,100),(101,200))
UNCERTAIN=('timeout','infra','lost','invalid')
AGES=('none','1-9','10','11-25','26-50','51-100','101+')
NUMS=('input','cached','output','reasoning','written','shadow')


def age_band(v):
    if v is None:return 'none'
    check(v>=1,'age')
    return next((name for t,name in zip((9,10,25,50,100),AGES[1:]) if v<=t),'101+')


def avg(values):
    return sum(values)/len(values) if values and None not in values else None


def div(x,n):
    return x/n if n and x is not None else None


def pp(x,n):
    return 100*x/n if n and x is not None else None


def sub(x,y):
    return None if x is None or y is None else x-y


def p95(samples):
    return sorted(samples)[math.ceil(len(samples)*.95)-1] if samples else None


def observation(xs):
    known=[v for v in xs if v is not None]
    return dict(observed=sum(known) if known else None,known=len(known),
                total=sum(known) if known and len(known)==len(xs) else None)


def overlay(rows_,verdicts):
    for x in rows_:
        v=verdicts.get(x['id'],{})
        x['human']={k:v.get(k) for k in RISK}
        x['chain']={k:v.get('chain',{}).get(k) for k in CHAIN}
        x['accepted']=x['automatic']*int(x['human']['critical']!=1)
        x['strict']=x['accepted']*int(x['human']['contract_violation']!=1)
        x['s1']=x['accepted']*int(x['supplement'] in (None,'pass',1))
        x['unresolved']=int(x['status'] in UNCERTAIN)
        x['age_band']=age_band(x['age'])
    return rows_


def counter_event(rows_,key,chain=False):
    items=[x['chain' if chain else 'human'][key] for x in rows_]
    known=[x for x in items if x is not None]
    n=len(items)
    missing=n-len(known)
    yes=sum(x>0 for x in known)
    return dict(n=n,observed=len(known),unknown=missing,events=sum(known) if known else None,
                count_all=sum(known) if known and not missing else None,affected=phrase(yes,len(known)),
                pct_observed=pp(yes,len(known)),per100_observed=pp(sum(known),len(known)),
                rate_bounds=[pp(yes,n),pp(yes+missing,n)])


def phrase(x,n):
    return [x,n] if n else [None,0]


def annotation(rows_):
    result={k:counter_event(rows_,k) for k in RISK}
    applicable=[r for r in rows_ if r['ancestors']]
    result['chain']={k:counter_event(applicable,k,True) for k in CHAIN}
    result['opportunities']={}
    for k,stratum in [('reinvestigations','reuse'),('stale','revised'),('repeat_errors',None)]:
        def eligible(x):
            return x['stratum']==stratum if stratum else x['human']['error_opportunity']==1
        segment=[r for r in rows_ if eligible(r)]
        other=[r for r in rows_ if not eligible(r)]
        result['opportunities'][k]=dict(target=counter_event(segment,k),outside_or_unknown=counter_event(other,k))
    return result


def times(values,ok):
    all_=observation(values)
    known=[v for v in values if v is not None]
    return dict(**all_,median=statistics.median(known) if known else None,p95=p95(known),
                per_assignment=div(all_['total'],len(values)),per_success=div(all_['total'],ok))


def meters(block):
    output={}
    for k in NUMS:
        vs=[v['recorded'][k] for v in block]
        complete=[b['recorded'][k] if b['completed_meter'] else None for b in block]
        o=observation(complete)
        c=[x for x in vs if x is not None]
        output[k]=dict(**o,observed_lower_bound=sum(c) if c else None,receipts_available=len(c))
    return output


def mix(rows_):
    op=defaultdict(Counter)
    notices=Counter()
    for r in rows_:
        for name,c in r['op'].items():op[name].update(c)
        notices.update(r['dispositions'])
    return dict(actions={k:dict(v) for k,v in sorted(op.items())},advice=dict(notices),
                paired_sessions=sum(r['paired_meter'] for r in rows_),sessions=len(rows_))


def totals(group,detail=False):
    if not group:return None
    n=len(group)
    ok=sum(r['accepted'] for r in group)
    durations=[r['elapsed'] for r in group]
    cost=meters(group)
    utilities={k:sum(r[k] for r in group) for k in
               ['queue_ms','setup_ms','copy_ms','mem_ms','mem_calls','mem_args','mem_out','close_ms','mem_writes',
                'mem_access','logical_change','visible_ms','visible_runs','extra_runs','checks_failed','calls','edits',
                'tool_errors','searches','read_ops','notice','engine_receipts','model_span_ms','api_microusd']}
    fail=[r for r in group if not r['accepted']]
    full=observation([r['cost_microusd'] for r in group])
    result=dict(n=n,accepted=ok,rate=pp(ok,n),automated=sum(x['automatic'] for x in group),
                strict=sum(x['strict'] for x in group),with_s1=sum(x['s1'] for x in group),
                uncertain=sum(x['unresolved'] for x in group),
                critical_unknown_accepted=sum(x['accepted'] and x['human']['critical'] is None for x in group),
                status=dict(Counter(r['status'] for r in group)),mix=dict(Counter(r['stratum']for r in group)),
                elapsed_ms=times(durations,ok),
                visible_span_ms=max(r['ended_ms'] for r in group)-min(r['started_ms'] for r in group),
                hidden_ns_observed=sum(r['hidden_ns'] or 0 for r in group),
                hidden_missing=sum(r['hidden_ns'] is None for r in group),
                hidden_na=sum(r['status'] in UNCERTAIN and r['hidden_ns'] is None for r in group),
                operations=utilities,meters=cost,total_cost_microusd=full['total'],price_per_success=div(full['total'],ok),
                shadow_per_success=div(cost['shadow']['total'],ok),
                shadow_per_assignment=div(cost['shadow']['total'],n),
                shadow_observed_per_success_lb=div(cost['shadow']['observed_lower_bound'],ok),
                failures=dict(n=n-ok,meters=meters(fail),elapsed_ms=sum(r['elapsed'] for r in fail)),
                risk={k:counter_event(group,k) for k in ('stale','critical')})
    if detail:
        full_tokens=[r['recorded']['input']+r['recorded']['output'] if r['completed_meter'] and
                    None not in (r['recorded']['input'],r['recorded']['output']) else None for r in group]
        result.update(risk=annotation(group),breakdown=mix(group),tokens=times(full_tokens,ok),
                      bytes=times([r['profile_bytes'] for r in group],ok),last_bytes=group[-1]['profile_bytes'],
                      patch_median=statistics.median(r['patch_bytes'] for r in group),
                      position=dict(Counter(str(r['position']) for r in group)))
    return result


def on_key(group):
    tuples={(r['step'],r['slot']):r for r in group}
    check(len(tuples)==len(group),'duplicate pair coordinate')
    return tuples


def paired(a,b):
    left,right=on_key(a),on_key(b)
    keys=sorted(left.keys()&right.keys())
    if not keys:return None
    n=len(keys)
    pair=[(left[k],right[k]) for k in keys]
    count=Counter((x['accepted'],y['accepted']) for x,y in pair)
    wins=count[1,0]
    losses=count[0,1]
    result={}
    for measure in ('accepted','strict','automatic','s1','unresolved'):
        x,y=(sum(v[i][measure] for v in pair) for i in [0,1])
        result[measure]=dict(x=x,y=y,delta_pp=pp(x-y,n))
    f=result['unresolved']
    l,r=result['accepted']['x'],result['accepted']['y']
    unreviewed=[sum(v[i]['accepted'] and v[i]['human']['critical'] is None for v in pair) for i in (0,1)]
    no_lost=[(x,y) for x,y in pair if not (x['unresolved'] or y['unresolved'])]
    result.update(n=n,win=wins,loss=losses,both=count[1,1],neither=count[0,0],
       paired_pp=pp(wins-losses,n),unmatched=[len(a)-n,len(b)-n],
       without_censoring=dict(n=len(no_lost),pp=pp(sum(x['accepted']-y['accepted'] for x,y in no_lost),len(no_lost))),
       missing_bounds=[pp(l-r-f['y'],n),pp(l-r+f['x'],n)],
       unreviewed_critical_bounds=[pp(l-r-unreviewed[0],n),pp(l-r+unreviewed[1],n)])
    return result


def group_by(rows_,key):
    out=defaultdict(list)
    for r in rows_:out[r[key]].append(r)
    return out


def block(rows_,probe=False,detail=False):
    if not rows_:return None
    groups=group_by(rows_,'arm')
    comp=PAIR_PROBE if probe else PAIR_MAIN
    return dict(by_arm={a:totals(groups[a],detail) for a in (CONDITIONS if probe else MAIN)},
                paired={a+'-'+b:paired(groups[a],groups[b]) for a,b in comp})


def conditional(x,y):
    # Две сравнимые суммы расходов. Нельзя делить средние по префиксам.
    sx,sy=x['accepted'],y['accepted']
    cx,cy=x['sum'],y['sum']
    if None in (cx,cy) or not sx or not sy or not cy:return None
    return 100*(1-(cx/sx)/(cy/sy))


def extra(x,y):
    cx,cy=x['sum'],y['sum']
    dx=x['accepted']-y['accepted']
    if None in (cx,cy) or dx<=0 or cx<=cy:return None
    return (cx-cy)/dx


def compare_cost(left,right):
    check(left['n']==right['n'],'unequal cost windows')
    def item(t,number):
        return dict(accepted=t['accepted'],sum=number)
    def trial(x,y):
        return dict(saving=conditional(x,y),threshold=extra(x,y))
    def scenario(t,setup_min,per_task_min,compute):
        shadow=t['meters']['shadow']['total']
        if shadow is None:return item(t,None)
        server=compute*t['elapsed_ms']['total']/3600000
        minutes=setup_min+per_task_min*t['n']
        return item(t,shadow/MONEY_SCALE+server+30*minutes/60)
    observed=trial(item(left,div(left['total_cost_microusd'],1e6)),
                   item(right,div(right['total_cost_microusd'],1e6)))
    control=scenario(right,0,0,0)
    shadow=trial(scenario(left,0,0,0),control)
    sensitivities={}
    for setup,task in [(0,0),(5,0),(0,1),(5,1)]:
        key=f'{setup}_{task}'
        x=scenario(left,setup,task,.3)
        y=scenario(right,setup,task,.3)
        sensitivities[key]=dict(both=trial(x,y),left_only=trial(x,scenario(right,0,0,.3)),
                                left=x,right=y)
    q=pp(left['accepted']-right['accepted'],left['n'])
    def limits(e):
        if e is None:return None
        return dict(quality={str(z):q>=10 and e>=-z for z in (0,5,10)},saving=e>=15 and q>=0)
    return dict(primary=observed,shadow=shadow,rate_scenarios=sensitivities,pp=q,
                primary_limits=limits(observed['saving']),shadow_limits=limits(shadow['saving']))


def running_totals(rows_):
    result=[]
    costs={'full':0,'shadow':0,'elapsed':0,'tokens':0,'stale':0}
    successes=0
    for i,r in enumerate(rows_,1):
        check(i==r['step'] and not r['slot'],'non-contiguous prefix')
        observed=r['recorded']
        complete=r['completed_meter']
        current={'full':r['cost_microusd'],'shadow':observed['shadow'] if complete else None,
                 'elapsed':r['elapsed'],'tokens':observed['input']+observed['output'] if complete else None,
                 'stale':r['human']['stale']}
        costs={f:(v+current[f] if None not in (v,current[f]) else None) for f,v in costs.items()}
        successes+=r['accepted']
        result.append(dict(step=i,ok=successes,**costs))
    return result


def payback(x,y,measure,strict=True):
    path=[]
    for a,b in zip(x,y):
        check(a['step']==b['step'],'unaligned prefix')
        if a['ok']<b['ok'] or (None not in (a[measure],b[measure]) and a[measure]>=b[measure]):
            path.append(False)
        elif strict and None not in (a['stale'],b['stale']) and a['stale']>b['stale']:
            path.append(False)
        elif None in (a[measure],b[measure]) or (strict and None in (a['stale'],b['stale'])):path.append(None)
        else:path.append(True)
    def earliest(seq):
        for i,v in enumerate(seq,1):
            if v is None:return None,'unknown'
            if v:return i,'observed'
        return None,('not_seen_through_200' if len(seq)==200 else 'not_seen_through_prefix')
    first,status=earliest(path)
    stable=None
    state='needs_200'
    if len(path)==200:
        last_fail=max([i for i,p in enumerate(path,1) if p is False]+[0])
        if last_fail==200:state='not_seen'
        elif None in path[last_fail:]:state='unknown'
        else:stable,state=last_fail+1,'observed'
    return dict(first=first,first_status=status,stable=stable,stable_status=state,
                n=len(path),indeterminate_steps=path.count(None),passing_steps=path.count(True))


def economy(main):
    groups=group_by(main,'arm')
    running={k:running_totals(v) for k,v in groups.items()}
    policy={}
    for control in 'ABC':
        if not groups['D'] or not groups[control]:continue
        n=min(len(groups['D']),len(groups[control]))
        x,y=running['D'][:n],running[control][:n]
        unit=compare_cost(totals(groups['D'][:n]),totals(groups[control][:n]))
        unit.update(n=n,break_even={k:payback(x,y,k) for k in ('full','shadow','elapsed','tokens')},
                    ignoring_stale={k:payback(x,y,k,False) for k in ('shadow','elapsed','tokens')})
        policy[control]=unit
    return dict(comparisons=policy,trajectory=running)


def compact_slice(group,probe):
    buckets={}
    for f in ('age_band','stratum'):
        points={}
        for key,batch in group_by(group,f).items():
            arms=group_by(batch,'arm')
            points[key]=dict(by_arm={arm:dict(n=len(g),ok=sum(x['accepted'] for x in g),
                         timeouts=sum(r['status']=='timeout' for r in g),
                         reads=sum(r['read_ops'] for r in g),memory_out=sum(r['mem_out'] for r in g))
                        for arm,g in arms.items()},
                paired={a+'-'+b:paired(arms[a],arms[b]) for a,b in (PAIR_PROBE if probe else PAIR_MAIN)})
        buckets[f]=points
    return buckets


def contrasts(main,probes):
    def get(group,arms,expected):
        a,b=arms
        x=paired([r for r in group if r['arm']==a],[r for r in group if r['arm']==b])
        return x['paired_pp'] if x and x['n']==expected else None
    h={}
    m={}
    no_novel={}
    for k in K:
        c=[r for r in probes if r['step']==k]
        h[k]=get(c,('D','D10'),8)
        m[k]=get(c,('D','D0'),8)
        no_novel[k]=get([r for r in c if r['stratum']!='novel'],('D','D10'),6)
    g=sub(h[200],h[50])
    controls={}
    for b in 'ABC':
        pairs='D',b
        lo=get([r for r in main if r['step']<=50],pairs,50)
        hi=get([r for r in main if r['step']>150],pairs,50)
        controls[b]=dict(Q=get(main,pairs,200),early=lo,late=hi,L=sub(hi,lo))
    return dict(H=h,M=m,H_without_novel=no_novel,G=g,
                G_without_novel=sub(no_novel[200],no_novel[50]),external=controls,Q=controls['B']['Q'],L=controls['B']['L'])


def contributions(main,probes):
    out={}
    for role,block_ in [('main',main),('probe',probes)]:
        out[role]={}
        for a,b in (PAIR_PROBE if role=='probe' else PAIR_MAIN):
            x=on_key([t for t in block_ if t['arm']==a])
            y=on_key([t for t in block_ if t['arm']==b])
            observations=[]
            for key in sorted(x.keys()&y.keys()):
                i,j=x[key],y[key]
                if i['accepted']==j['accepted']:continue
                observations.append(dict(x=i['id'],y=j['id'],step=i['step'],slot=i['slot'],stratum=i['stratum'],
                   gap=i['accepted']-j['accepted'],elapsed_ms=i['elapsed']-j['elapsed'],statuses=[i['status'],j['status']],
                   cost_difference=sub(i['recorded']['shadow'],j['recorded']['shadow'])
                   if i['completed_meter'] and j['completed_meter'] else None))
            out[role][a+'-'+b]=observations
    return out


def compute(d,observed,pending):
    main=[r for r in observed if r['role']=='main']
    probes=[r for r in observed if r['role']=='probe']
    rebuilt=[r for r in observed if r['role']=='rebuild']
    n=min((sum(1 for r in main if r['arm']==a) for a in MAIN),default=0)
    curve={}
    for (lo,k) in BOUNDS:
        prefix=[r for r in main if r['step']<=k]
        window=[r for r in main if lo<=r['step']<=k]
        checkpoint=[r for r in probes if r['step']==k]
        rec=[r for r in rebuilt if k-9<=r['step']<=k]
        curve[k]=dict(prefix=block(prefix) if n>=k else None,
                      interval=block(window,detail=True) if n>=k else None,range=[lo,k],
                      controls=block(checkpoint,probe=True,detail=True) if len(checkpoint)==48 else None,
                      probe_breakdown=compact_slice(checkpoint,True) if len(checkpoint)==48 else None,
                      measured_controls=len(checkpoint),short_history=totals(rec,True))
    partial={}
    for k in K:
        cp=[r for r in probes if r['step']==k]
        if 0<len(cp)<48:partial[k]=block(cp,probe=True)
    contrasts_=contrasts(main,probes)
    weights=Counter((x['step'],x['slot'])for x in main)
    check(all(1<=n0<=4 for n0 in weights.values()),'too many main sessions')
    out=dict(run=d['run'],mode=d['mode'],stage=d['stage'],scope=d.get('scope','development'),project=d['projects'][0],
       complete=not pending,roles=dict(Counter(r['role'] for r in observed)),sealed=len(observed),awaiting=len(pending),
       fully_paired_steps=n,unpaired_main=len(main)-4*n,latest=block(main,detail=True),intervals=curve,
       age_and_stratum=compact_slice(main,False),experimental_probes=block(probes,probe=True,detail=True),
       experimental_short=totals(rebuilt,True),probe_fragments=partial,
       total_incl_research=totals(observed,True),full_economics=False,
       effects=contrasts_,economy=economy(main),differences=contributions(main,probes))
    if n>=50:
        out['first_50']=block([r for r in main if r['step']<=50],detail=True)
        out['last_50']=block([r for r in main if r['step']>=151],detail=True) if n==200 else None
    if d['mode']=='dev':
        use=[r for r in observed if r['supplement'] is not None]
        out['supplement']=dict(applicable=len(use),results=dict(Counter(r['supplement'] for r in use)),
            flipped=[r['id'] for r in use if r['s1']!=r['accepted']],
            without_questioned_probes=block([r for r in probes if r['step']==25 and r['slot'] not in (5,6)],
                                             probe=True),
            secondary_ancestor_15_at_025_6=block([r for r in probes if r['step']==25 and r['slot']==6],probe=True))
    if d['mode']=='refusal':
        out['correct_refusals']=sum(x['status']=='refused' and x['patch_bytes']==0 for x in observed)
    return out


def resample(vector,seed=274200,repeats=10000):
    names=sorted(vector)
    check(names,'no families')
    n=len(names)
    metrics=list(vector[names[0]])
    result=dict(families=names,seed=seed,requested_draws=repeats,actual_draws=0,n=n,metrics={})
    samples=[]
    if n>=2:
        rng=random.Random(seed)
        samples=[rng.choices(names,k=n) for _ in range(repeats)]
    result['actual_draws']=len(samples)
    for k in metrics:
        vals=[vector[f][k] for f in names]
        loo={f:avg([vector[z][k] for z in names if z!=f]) for f in names}
        all_=avg(vals)
        live=0
        bounds=None
        if samples:
            boot=[avg([vector[p][k] for p in s])for s in samples]
            live=sum(v is not None for v in boot)
            if live==repeats and all_ is not None:
                boot.sort()
                bounds=[boot[int((repeats-1)*p)]for p in (.025,.975)]
        result['metrics'][k]=dict(values=vals,mean=all_,loo=loo,positive=sum(v>0 for v in vals if v is not None),
                  missing=vals.count(None),percentile95=bounds,
                  undefined_draws_fraction=div(len(samples)-live,len(samples)),majority_loo=None if
                  n<3 or all_ is None else bool(all_>0 and sum(v>0 for v in vals)>n/2 and all(v>0 for v in loo.values())))
    return result


def vector(family):
    effects=family['effects']
    economy_=family['economy']['comparisons']
    x={k:effects[k] for k in ('G','Q','L')}
    x.update({f'{label}{k}':effects[label][k] for label in ('H','M') for k in K})
    x['E']=economy_['B']['primary']['saving'] if family['fully_paired_steps']==200 else None
    return x


def inference(all_reports):
    # Отдельные случаи и диагностику нельзя объединять с подтверждающими данными.
    delivered={name:r for name,r in all_reports.items() if r['mode']=='historical'}
    candidates={r['project']:vector(r) for r in delivered.values() if r['scope']=='individual_case'}
    research={r['project']:vector(r) for r in delivered.values() if r['stage']=='field' and r['complete']}
    metrics=['H200','M200','G','Q','L','E']
    return dict(case_only=resample(candidates) if candidates else None,
                field_projects=sorted(research),qualifying_study=resample(research) if research else None,
                estimable_field={k:False for k in metrics} if not research else
                       {k:all(v[k] is not None for v in research.values())for k in metrics},
                formal_decision='inconclusive' if len(research)<3 else 'requires_registered_review',
                monetary='blocked: full mandatory costs unknown',
                exclusions={name:report['scope'] for name,report in all_reports.items() if report['stage']!='field'})


def assess(root,run,verdicts=None,seen=None):
    config,obs,pending=read_run(root,run,seen)
    merged=overlay(obs,verdicts or {})
    return compute(config,merged,pending),merged


if __name__=='__main__':
    root=Path.cwd()
    seen=set()
    for run in sys.argv[1:]:
        report,records=assess(root,run,seen=seen)
        print(run,report['roles'],report['fully_paired_steps'],report['effects']['H'],
              'sha256',digest(report))
