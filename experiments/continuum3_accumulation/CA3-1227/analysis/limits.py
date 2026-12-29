"""Пороги недостающего ресурса вместо подстановки цены для цензурированной сдачи."""
from fractions import Fraction
from facts import K,MONEY_SCALE,check,load
from stats import BOUNDS

TARGET=(100,105,110,85)


def unit(receipt,field):
    v=receipt['recorded']
    if field=='seconds':return Fraction(receipt['elapsed'],1000)
    if field=='tokens':
        return None if None in (v['input'],v['output']) else Fraction(v['input']+v['output'])
    if field=='shadow':
        return Fraction(v['shadow'],MONEY_SCALE) if v['shadow'] is not None else None
    raise ValueError('unknown resource')


def cost(items,field):
    values=[unit(r,field) for r in items]
    floor=sum((v for v in values if v is not None),Fraction())
    exact=sum(v is not None and (r['completed_meter'] or field=='seconds') for v,r in zip(values,items))
    partial=sum(v is not None for v in values)-exact
    missing=len(values)-exact-partial
    accepted=sum(r['accepted'] for r in items)
    return dict(total=len(items),accepted=accepted,known=exact,partial=partial,missing=missing,
            minimum=floor if exact+partial else None,complete=(exact==len(items) and exact>0))


def barrier(d,x,percent):
    """v ≥ intercept + slope·u for nonnegative u,v; no imputed tails."""
    a,b=d['accepted'],x['accepted']
    if not a or not b or d['minimum'] is None or x['minimum'] is None or not x['minimum']:return None
    slope=Fraction(100*b,percent*a)
    intercept=slope*d['minimum']-x['minimum']
    possible=None
    if intercept>0 and x['complete']:possible=False
    elif intercept<=0 and d['complete']:possible=True
    return dict(at_d_floor=float(intercept),slope=float(slope),resource_condition=possible)


def disclose(info):
    right=info['minimum']
    share=float(right/info['accepted']) if right is not None and info['accepted'] else None
    return dict(**{k:v for k,v in info.items() if k!='minimum'},
                minimum=float(right) if right is not None else None,minimum_per_success=share)


def compare(left,right,field):
    d=cost(left,field)
    x=cost(right,field)
    return dict(D=disclose(d),X=disclose(x),
                thresholds={str(pct):barrier(d,x,pct) for pct in TARGET})


def subset(items,installation,compute):
    check(all(r['completed_meter'] and r['recorded']['shadow'] is not None for r in items),'incomplete subset')
    sums={k:sum(r['recorded'][k] for r in items) for k in ('input','cached','output')}
    billed=sum((unit(r,'shadow') for r in items),Fraction())
    undiscounted=Fraction(8*sums['input']+40*sums['output'],1_000_000)
    check(undiscounted-billed==Fraction(76*sums['cached'],MONEY_SCALE),'cache price drift')
    # В пределах полного ряда установка относится только к шагу 1. В выбранной паре
    # сравниваем отдельно, не считая стоимость измеренной для исключённого шага.
    setup=Fraction(installation,3_600_000)*compute if any(r['step']==1 for r in items) else Fraction()
    server=compute*sum(r['elapsed'] for r in items)/3_600_000
    return dict(n=len(items),accepted=sum(r['accepted'] for r in items),**sums,
                shadow=float(billed),no_cache=float(undiscounted),server=float(server),
                plus_compute=float(billed+server),plus_reinstall=float(billed+server+setup),reinstall=float(setup))


def bundle(rows,arm,installation,compute):
    left=[d for d,x in rows]
    right=[x for d,x in rows]
    observed=[(d,x) for d,x in rows if all(z['completed_meter'] and z['recorded']['shadow'] is not None
                                          for z in (d,x))]
    a=subset([v[0] for v in observed],installation['d'],compute)
    b=subset([v[1] for v in observed],installation.get(arm.lower(),0),compute)
    available={}
    for key in ('shadow','no_cache','plus_compute','plus_reinstall'):
        value=None
        if a['accepted'] and b['accepted'] and b[key]:
            value=100*(1-(a[key]*b['accepted'])/(a['accepted']*b[key]))
        available[key]=value
    common=dict(n=len(observed),D=a,X=b,percent_difference_per_success=available,
                steps=[x['step'] for d,x in observed],contains_launch=bool(observed and observed[0][0]['step']==1))
    return dict(n=len(rows),start=left[0]['step'],end=left[-1]['step'],
       measures={field:compare(left,right,field) for field in ('shadow','seconds','tokens')},
       complete_shadow_pairs=common)


def measure(root,inputs):
    tariff=load(root/'reg/rates.json')
    check([tariff['short'][k] for k in ('input','cache_read','output')]==[8,0.4,40],'tariff')
    cost_hour=Fraction(str(tariff['sensitivity']['compute_hour']))
    install=load(root/'evidence/install-rehearsal.json')['prepared_ms']
    check(all(type(install[k]) is int and install[k]>0 for k in ('c','d')),'setup')
    material=[r for r in inputs if r['role']=='main']
    table={(r['step'],r['arm']):r for r in material}
    check(len(table)==len(material),'unpaired records')
    result={}
    for arm in 'ABC':
        steps=sorted(t for t,x in table if x==arm and (t,'D') in table)
        if not steps:continue
        check(steps==list(range(1,steps[-1]+1)),'incomplete prefix')
        series=[(table[t,'D'],table[t,arm]) for t in steps]
        def calc(items):return bundle(items,arm,install,cost_hour)
        result[arm]=dict(latest=calc(series),prefix={str(k):calc(series[:k]) for k in K if k<=len(series)},
             interval={f'{a}-{b}':calc(series[a-1:b]) for a,b in BOUNDS if b<=len(series)})
    return result
