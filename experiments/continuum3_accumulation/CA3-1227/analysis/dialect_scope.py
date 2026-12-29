"""Дополнительная оценка совместимости диалектов: из описи и двух порядков, без Docker."""
from collections import Counter
import re
from facts import check,digest,filehash,load,rows,uniq

REG='export/hist02/dialect-registry.jsonl'
OUT='export/hist02/dialect-scope.jsonl'
PLAN='export/hist02/dialect-plan.jsonl'
EXPECTED='src/sqlfluff/core/dialects/__init__.py'
HEX=re.compile('[a-f0-9]{64}')
NAME=re.compile('[a-z][a-z0-9_]{0,40}')
FAIL={'missing','init','init_repeat','init_drop','parse','not_clean'}
UNSURE={'unavailable','unstable'}


def design(root,inventory):
    file=root/'export/hist02'
    inputs=uniq(rows(file/'primary.jsonl'))
    cards=sorted((r for r in rows(file/'cards.jsonl')if not r['slot']),key=lambda r:r['step'])
    edits=uniq(rows(file/'similarity.jsonl'))
    session={(r['step'],r['arm']):r for r in rows(root/'reg/hist02/plan.jsonl')if r['role']=='main'}
    check(len(cards)==len(inventory)==200 and len(session)==800,'missing history')
    for t,(q,base) in enumerate(zip(cards,inventory,strict=True),1):
        keys=base['dialects']
        check(keys==sorted(set(keys)) and 2<=len(keys)<=50 and all(NAME.fullmatch(k) for k in keys)
              and base['step']==t==q['step'] and q['visible']==base['visible']
              and HEX.fullmatch(base['registry']),'dialect roster changed')
        ref=load(root/'evidence/witness-p02-bridge1'/f'{t:03}-reference.json')
        check(ref['ok'] and ref['trial']['id']==q['key'] and ref['trial']['judge']==q['judge'],'reference changed')
        def target(arm,subject):
            return dict(step=t,visible=q['visible'],key=q['key'],entry=q['entry'],arm=arm,subject=subject,
                        registry=digest(base),judge=q['judge'])
        yield target('input',dict(changes=digest({})))
        yield target('reference',dict(changes=ref['trial']['edit']))
        for arm in 'ABCD':
            rr=session[t,arm]
            i=rr['id']
            r=inputs[i]
            check(rr['judge']==q['judge'] and rr['task']==q['task'] and rr['snapshot']==q['snapshot'] and
                  r['visible']==base['visible'] and r['source']=='raw/hist02/packets/'+i[:20],'bad source')
            if r['completion']['status']!='completed':
                check(not r['judgment']['success'],'interrupted recorded success')
                continue
            check(r['judgment']['status']in ('judged','refused'),'not completed')
            yield target(arm,dict(id=i,accepted=r['judgment']['success'],changes=digest(edits[i]['touched']),
                   edit=r['artifacts']['changes.json'],patch=r['artifacts']['patch.diff'],receipt=r['response_sha256']))


def normalize(row,job,dialects):
    check(set(row)=={'job','script','payload','response','status','results','matches','duration_ms','start_ms','digest'}
          and row['job']==digest(job) and row['script']==job['script']
          and all(HEX.fullmatch(row[k])for k in ('script','payload','response'))
          and row['digest']==digest({k:v for k,v in row.items()if k!='digest'})
          and type(row['duration_ms'])is int and row['duration_ms']>=0
          and type(row['start_ms'])is int and row['start_ms']>0,'unbound dialect run')
    if row['status']=='measured':
        check(type(row['matches'])is bool and type(row['results'])is list and
              len(row['results'])==len(dialects) and set(row['results'])<=FAIL|{'ok'},'unrecognized result')
        current=row['results'][::-1] if job['reverse'] else row['results']
        return dict(zip(dialects,current,strict=True))
    check(row['status'] in {'timeout','process','unavailable'} and row['results'] is None and
          row['matches'] is None,'unrecognized technical failure')
    return dict.fromkeys(dialects,'unavailable')


def merge(a,b):
    if 'unavailable' in (a,b):return 'unavailable'
    return a if a==b else 'unstable'


def assess(keys,first,second,observed):
    common=[x for x in keys if first[x]==second[x]=='ok']
    diff={x:observed[x]for x in common if observed[x]in FAIL}
    unknown={x:observed[x]for x in common if observed[x]in UNSURE}
    passed=sum(observed[x]=='ok' for x in common)
    check(len(diff)+len(unknown)+passed==len(common),'unsupported dialect outcome')
    state='different' if diff else 'unknown' if unknown or not common else 'pass'
    return dict(dialects=len(keys),eligible=len(common),passed=passed,changed=diff,unknown=unknown,state=state)


def describe(items):
    counts=Counter(r['state']for r in items)
    return dict(n=len(items),different=counts['different'],unknown=counts['unknown'],passed=counts['pass'],
                possible=sum(r['dialects']for r in items),eligible=sum(r['eligible']for r in items),
                ok=sum(r['passed']for r in items),uncertain=sum(len(r['unknown'])for r in items),
                changed=sum(len(r['changed'])for r in items))


def report(root):
    gate=load(root/'journal/dialect-inputs.json')
    for f in (REG,PLAN):
        check(filehash(root/f)==gate['frozen_files'][f],'changed dialect protocol')
    inventory=rows(root/REG)
    log=iter(zip(rows(root/PLAN),rows(root/OUT),strict=True))
    controls={}
    codes=Counter()
    outcomes=[]
    scripts={}
    elapsed=0
    disagreements=0
    for target in design(root,inventory):
        t=target['step']
        arm=target['arm']
        keys=inventory[t-1]['dialects']
        orders=[]
        for reverse in (False,True):
            job,r=next(log)
            check(set(job)=={'source','reverse','script'} and job['source']==target and
                  reverse is job['reverse'] and scripts.setdefault((t,reverse),job['script'])==job['script'],
                  'incorrect dialect binding')
            orders.append(normalize(r,job,keys))
            if arm=='input' and r['status']=='measured':
                check(r['matches'],'historical registry mismatch')
            codes[r['status']]+=1
            if r['matches'] is False:disagreements+=1
            elapsed+=r['duration_ms']
        obs={k:merge(orders[0][k],orders[1][k])for k in keys}
        if arm in ('input','reference'):
            controls.setdefault(t,{})[arm]=obs
        else:
            subject=target['subject']
            found=assess(keys,controls[t]['input'],controls[t]['reference'],obs)
            outcomes.append(dict(step=t,arm=arm,id=subject['id'],accepted=subject['accepted'],**found))
    check(next(log,None)is None,'unexpected dialect run')
    summary={}
    for arm in ('A','B','C','D','all'):
        block=[r for r in outcomes if arm in (r['arm'],'all')]
        summary[arm]=dict(all=describe(block),accepted=describe([r for r in block if r['accepted']]),
                   outside27=describe([r for r in block if r['step']!=27]),
                   accepted_outside27=describe([r for r in block if r['step']!=27 and r['accepted']]))
    signals={a:dict(Counter(s for x in controls.values()for s in x[a].values()))for a in ('input','reference')}
    m=[len(e['dialects'])for e in inventory]
    return dict(calls=sum(codes.values()),status=dict(codes),registry_differences=disagreements,duration_ms=elapsed,
                minimum=min(m),maximum=max(m),controls=signals,summary=summary,
                submitted=len(outcomes),absent=800-len(outcomes)),outcomes
