"""Контроль старого поведения: сводка из переносимых криптографических отпечатков и квитанций."""
from collections import Counter, defaultdict
from pathlib import Path
import re
from facts import check,digest,filehash,load,rows,uniq


def coordinate(x):
    return x['step'],x['slot']


def expected_inputs(root):
    paths=('reg/compatibility.md','journal/freeze-hist02.json','export/hist02/cards.jsonl',
           'export/hist02/source-revisions.jsonl','roles/bridge_p02/bridge.py','roles/bridge_p02/p02_io.py',
           'roles/probes_p02/probes.py','analysis/check_previous.py','analysis/compatibility.py',
           'evidence/probe-scope-p02-one/scope.jsonl','analysis/probe_scope.py')
    return {f:filehash(root/f) for f in paths}


def classify(trials,n):
    check(type(n) is int and n>=2,'insufficient early cases')
    states=[t['status'] for t in trials]
    if states==['infrastructure']:return 'infra'
    check(len(trials)==3,'truncated trials')
    for t in trials:
        if t['status']=='assessed':
            check(type(t['ok']) is int and t['n']==n and 0<=t['ok']<=n,'case count')
    if not all(t==trials[0] for t in trials):return 'unstable'
    kind=states[0]
    if kind=='assessed':return 'passes' if trials[0]['ok']==n else 'mismatch'
    if kind in ('timeout','control'):return kind
    check(kind in ('error','process','import'),'new trial outcome')
    return 'runtime'


def assess_repeat(r,target,patch):
    check(r['target']==target and r['patch']==patch and
          r['digest']==digest({k:v for k,v in r.items() if k!='digest'}),'incorrect transfer link')
    check(r['state']==classify(r['trial'],r['n']),'wrong transfer decision')
    check(all(re.fullmatch('[a-f0-9]{64}',v) for v in [r['capsule'],r['test']]+[x['body'] for x in r['trial']]),
          'bad trial receipt')
    check(r['elapsed_ms']>=0 and r['started_ms']>0,'wrong timing')


def score_controls(root):
    path=root/'export/hist02'
    inputs=expected_inputs(root)
    if (root/'journal/compatibility-start.json').exists():
        expected=load(root/'journal/compatibility-start.json')['frozen_files']
        check(all(expected.get(k)==v for k,v in inputs.items()),'changing control inputs')
    cases={coordinate(x):x for x in rows(path/'cards.jsonl')}
    fixed=rows(path/'compatibility-gate.jsonl')
    edges={}
    tests={}
    sums=defaultdict(Counter)
    details=[]
    for r in fixed:
        t,s=key=coordinate(r)
        c=cases[key]
        a,=c['ancestors']
        check(a==r['source'] and r['old']==(t-a>10) and c['key']==r['key'] and
              c['stratum']==r['stratum'] and key not in edges,'incorrect matched dependency')
        prior=cases[a,0]
        check(prior['judge']==r['early_judge'],'different early tests')
        proof=load(root/'evidence/witness-p02-bridge1'/f'{a:03}-reference.json')
        check(proof['ok'] and proof['trial']['judge']==r['early_judge'],'unvalidated early check')
        ctrl=r['controls']
        check(set(ctrl)==({'parent','reference','alternate'} if s else {'parent','reference'}),'missing alternate')
        test=ctrl['parent']['test']
        n=ctrl['parent']['n']
        check(tests.setdefault(a,(test,n))==(test,n),'inconsistent early tests')
        states={}
        check(len({rep['patch'] for rep in ctrl.values()})==len(ctrl),'identical change')
        for label,m in ctrl.items():
            patch=m['patch']
            if label=='parent':patch=digest({})
            elif not s:
                patch=load(root/'evidence/witness-p02-bridge1'/f'{t:03}-reference.json')['trial']['edit']
            assess_repeat(m,c['visible'],patch)
            check(test==m['test'] and n==m['n'],'condition drift')
            states[label]=m['state']
        passed=all(value=='passes' for value in states.values())
        check(passed==r['eligible'],'wrong compatibility status')
        body=dict(step=t,slot=s,earlier=a,stratum=r['stratum'],old=r['old'],checks=n,eligible=passed,states=states)
        details.append(body)
        edges[key]=body
        kind='probe' if s else 'main'
        for group in ('all',kind,kind+':'+c['stratum'],kind+(':old' if r['old'] else ':recent')):
            stats=sums[group]
            stats['links']+=1
            stats['eligible']+=int(passed)
            stats['executions']+=len(ctrl)
            stats['elapsed_ms']+=sum(u['elapsed_ms'] for u in ctrl.values())
            stats['all_positive_cases']+=n
            for label,state in states.items():stats[label+':'+state]+=1
    check(set(edges)=={k for k,c in cases.items() if c['ancestors']} and
          len(edges)==132 and sums['all']['executions']==294,'missing controls')
    return dict(edges=details,summary=sums)


def local(root,lab):
    controls=rows(root/'export/hist02/compatibility-gate.jsonl')
    cached=lab/'work/compatibility'
    for card in controls:
        for label,record in card['controls'].items():
            f=cached/'controls'/f"{card['step']:03}-{card['slot']}-{label}.json"
            check(record==load(f),'changed compatibility receipt')
    answered=root/'export/hist02/compatibility.jsonl'
    receipts=0
    if answered.is_file():
        for item in rows(answered):
            if item['receipt'] is not None:
                check(load(cached/'closed'/(item['id']+'.json'))==item['receipt'],'changed control repeat')
                receipts+=1
    return {'controls':sum(len(c['controls']) for c in controls),'sensitive_rechecks':receipts}
