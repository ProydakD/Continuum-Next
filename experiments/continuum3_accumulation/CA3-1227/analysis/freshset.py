"""Шум на S200. Не добавлять пробу в показатели исторической серии."""
from collections import Counter
import itertools
from pathlib import Path
import re
from facts import (REQUEST,EMPTY,check,digest,emit,events,evidence,filehash,load,rows,sha,uniq)
from stats import CONDITIONS, overlay, totals, paired

NAME='fresh02'
BASE='hist02'
ARMS=(*CONDITIONS,'U')
KIND=('reuse','reuse','revised','revised','unrelated','unrelated','novel','novel')
PAIRS=(('D','U'),('D','D10'),('U','D10'),('D','D0'),('U','D0'),('D10','D0'),
       ('D','A'),('D','B'),('D','C'),('B','A'),('C','A'),('D0','A'))
HEX=re.compile('[0-9a-f]{64}')


def terminal(root):
    plan=rows(root/'reg/hist02/plan.jsonl')
    last=[p for p in plan if p['step']==200 and p['slot']]
    groups={a:[p for p in last if p['arm']==a] for a in CONDITIONS}
    check(len(plan)==1080 and len(last)==48 and all(len(g)==8 for g in groups.values()),'no S200')
    snapshot=last[0]['snapshot']
    parents={a:g[0]['parent'] for a,g in groups.items()}
    check(all(p['snapshot']==snapshot and p['parent']==parents[p['arm']] for p in last) and
          parents['A'] is parents['D0'] is None,'unmatched end states')
    check(len({parents[k] for k in ('B','C','D','D10') if parents[k]})==4,'not four branches')
    index=uniq(plan)
    for k,value in parents.items():
        if value is not None:
            p=index[value]
            check(p['arm']==k and p['step']==200 and not p['slot'] and
                  p['role']==('rebuild' if k=='D10' else 'main'),'wrong branch')
    parents['U']=parents['D']
    return snapshot,parents


def schedule(cards,parents,salt):
    check(len(cards)==8 and len(uniq(cards,'task'))==len(uniq(cards,'judge'))==8 and
          len({c['snapshot'] for c in cards})==1 and HEX.fullmatch(salt),'eight disjoint controls')
    check(set(parents)==set(ARMS) and parents['D']==parents['U'] and
          parents['A'] is parents['D0'] is None,'wrong parent map')
    out=[]
    for slot,(c,kind) in enumerate(zip(cards,KIND,strict=True),1):
        check((c['project'],c['step'],c['slot'],c['stratum'])==('p02',200,slot,kind) and
              all(HEX.fullmatch(c[k]) for k in ('task','snapshot','judge')),'control identity')
        order=sorted(ARMS,key=lambda a:digest([274200,NAME,200,slot,a]))
        meta={k:c[k] for k in ('project','step','slot','stratum','task','snapshot','judge')}
        for i,a in enumerate(order,1):
            p=dict(**meta,arm=a,wave=slot,position=i,parent=parents[a],freeze=salt,role='probe')
            out.append(dict(**p,id=digest(p)))
    return out


def check_plan(plan):
    check(len(plan)==56 and len(uniq(plan))==56,'wrong fresh size')
    parent_index={p['arm']:p['parent'] for p in plan[:7]}
    check(set(parent_index)==set(ARMS) and all(HEX.fullmatch(str(parent_index[a])) for a in ('B','C','D','D10'))
          and len(set(parent_index.values()))==5,'wrong fresh profile source')
    check(plan==schedule(plan[::7],parent_index,plan[0]['freeze']),'not the registered control schedule')
    return {'p02':plan}


def registration(root):
    folder=root/'reg'/NAME
    freeze=load(root/'journal/freeze-fresh02.json')
    for name,value in freeze['files'].items():
        check(filehash(folder/name)==value,'registered supplemental file '+name)
    design=load(folder/'design.json')
    check(design['stage']=='dev' and design['mode']=='historical' and design['run']==NAME and
          design['settings']==REQUEST and design['cap']==dict(actions=32,seconds=360,files=5,lines=220),
          'wrong fresh operating conditions')
    snap,parents=terminal(root)
    cards=rows(root/'export/fresh02/cards.jsonl')
    base=rows(root/'export/hist02/cards.jsonl')
    prior={c['task'] for c in base}
    vis={c['visible'] for c in base if c['slot'] and c['step']==200}
    check(len(vis)==1 and len(cards)==8 and len(uniq(cards,'key'))==8 and
          freeze['cards']==filehash(root/'export/fresh02/cards.jsonl') and
          design['origin']==filehash(root/'journal/freeze-hist02.json') and
          design['sources']==parents and design['snapshot']==snap,'wrong S200 base')
    for c in cards:
        links=c['ancestors']
        check(c['run']==NAME and c['snapshot']==snap and c['visible'] in vis and c['task'] not in prior
              and c['historical_or_authored']=='authored_probe' and (not links)==(c['stratum']=='novel')
              and len(links)==len(set(links)) and all(type(t)==int and 1<=t<190 for t in links)
              and c['age']==(min(200-t for t in links) if links else None),'fresh requirement scope')
    protocol=load(folder/'protocol.json')
    check(protocol['card_sha256']==freeze['cards'] and protocol['design']==filehash(folder/'design.json')
          and all(filehash(root/f)==h for f,h in protocol['inputs'].items()),'fresh environment')
    plan=rows(folder/'plan.jsonl')
    check(plan==schedule(cards,parents,digest(protocol)) and freeze['plan']==sha(emit(plan)),'plan drift')
    check_plan(plan)
    return design,plan,{(c['step'],c['slot']):c for c in cards}


def sources(root):
    folder=root/'export'/BASE
    check((root/'journal/hist02-closed.json').is_file(),'original series must be sealed')
    att=load(folder/'attestation.json')
    primary=uniq(rows(folder/'primary.jsonl'))
    check(att['complete'] and att['sealed']==len(primary)==1080 and
          att['prefix_sha256']==filehash(folder/'primary.jsonl'),'incomplete S200')
    plan=uniq(rows(root/'reg/hist02/plan.jsonl'))
    _,parents=terminal(root)
    bound={}
    for rid in parents.values():
        if not rid or rid in bound:continue
        origin=primary[rid]
        check(origin['judgment']['status'] in ('judged','refused','timeout'),'parent status')
        target=(origin['logical_after'],origin['physical_after'])
        for key,p in plan.items():
            if p['slot'] and p['step']==200 and p['parent']==rid:
                r=primary[key]
                check((r['logical_before'],r['physical_before'])==target,'foreign donor')
        bound[rid]=dict(after=target[0],physical_after=target[1],state='sealed')
    check(len(bound)==4,'parent count')
    return dict(artifacts=bound,attestation=filehash(folder/'attestation.json'),
                origin=att['events'],responses=att['prefix_sha256'])


def read(root,seen=None):
    seen=set() if seen is None else seen
    design,plan,cards=registration(root)
    folder=root/'export'/NAME
    primary=rows(folder/'primary.jsonl')
    sealed=rows(folder/'sealed.jsonl')
    pending=rows(folder/'pending.jsonl')
    att=load(folder/'attestation.json')
    check(sha(emit(primary))==att['prefix_sha256']==filehash(folder/'primary.jsonl') and
          filehash(folder/'sealed.jsonl')==att['sealed_sha256'] and
          att['freeze']==filehash(root/'journal/freeze-fresh02.json') and att['planned']==56 and
          len(primary)+len(pending)==56 and att['pending']==len(pending) and
          att['sealed']==len(primary)==len(sealed) and att['complete']==(len(pending)==0),'not sealed')
    events(root,NAME,design,plan,primary,pending,att)
    index=uniq(primary)
    official=uniq(sealed)
    check(set(index)==set(official)=={x['id'] for x in plan[:len(primary)]} and len(primary)%7==0,
          'incomplete fresh block')
    if primary:
        src=load(root/'journal/fresh-parents.json')
        check(src==sources(root),'parent binding mismatch')
        for rid,v in src['artifacts'].items():
            index[rid]=dict(logical_after=v['after'],physical_after=v['physical_after'])
    result=[]
    previous_end=0
    for wave,block in itertools.groupby(plan[:len(primary)],key=lambda p:p['wave']):
        items=[]
        twins=[]
        for p in block:
            rid=p['id']
            r=index[rid]
            card=cards[200,p['slot']]
            check(r['run']==NAME and r['visible']==card['visible'],'foreign assignment')
            items.append(evidence(r,p,official[rid],seen,card,index,{}))
            if p['arm'] in ('D','U'):
                twins.append((r['logical_before'],r['physical_before'],r['profile_bytes'],r['tools']))
        times=[r['started_ms'] for r in items]
        check(times==sorted(times) and min(times)>=previous_end and len(twins)==2 and twins[0]==twins[1],
              'order, barrier or identical history violation')
        previous_end=max(r['ended_ms'] for r in items)
        result.extend(items)
    check(len(result)==len(primary),'dropped row')
    return design,result,pending


def report_contrasts(records):
    groups={a:[x for x in records if x['arm']==a] for a in ARMS}
    return {a+'-'+b:paired(groups[a],groups[b]) for a,b in PAIRS}


def interpret(pairs,previous):
    def effect(k):
        x=pairs[k]
        return x['paired_pp'] if x and x['n']==8 else None
    d,u,p,c,r=[effect(k) for k in ('D-D10','U-D10','D-D0','U-D0','D-U')]
    h10,h200,m200=previous
    if None in [d,u,p,c,r,h10,h200,m200]:return None
    x=pairs['D-U']
    noise=100*(x['win']+x['loss'])/x['n']
    advantage=min(d,u)
    trend=min(h200,m200,d,u,p,c)>0 and advantage>max(abs(h10),abs(r))
    return dict(R=r,F=d,P=p,copy_vs_D10=u,copy_vs_D0=c,initial_H10=h10,initial_H200=h200,initial_M200=m200,
                same_state_disagreement_pp=noise,sign_reproduced=trend,above_disagreement=trend and advantage>noise)


def analyze(root,seen,votes,main):
    design,obs,pending=read(root,seen)
    records=overlay(obs,votes)
    segments={}
    pairs=report_contrasts(records)
    for kind in sorted(set(KIND)):
        segments[kind]=report_contrasts([r for r in records if r['stratum']==kind])
    counts={a:totals([r for r in records if r['arm']==a],True) for a in ARMS}
    prior=main['H'][10],main['H'][200],main['M'][200]
    return dict(planned=56,sealed=len(records),pending=len(pending),scope='secondary_terminal_sample_only',
                primary=prior,contrasts=pairs,by_class=segments,by_arm=counts,
                assessment=interpret(pairs,prior)),records
