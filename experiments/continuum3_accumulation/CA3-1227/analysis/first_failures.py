"""Детализация двух исторических проверок на шагах с отклонёнными завершёнными сдачами."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
import time
ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':sys.path[:0]=[str(ROOT/'analysis'),str(ROOT/'lab')]
from facts import check,data,digest,emit,filehash,load,rows,sha,uniq

TARGET='export/hist02/per-check.jsonl'


def cases(base):
    folder=base/'export/hist02'
    plan=rows(base/'reg/hist02/plan.jsonl')
    cards={c['step']:c for c in rows(folder/'cards.jsonl') if c['slot']==0}
    p=uniq(rows(folder/'primary.jsonl'))
    similarity=uniq(rows(folder/'similarity.jsonl'))
    group=[i for i in plan if i['role']=='main' and p[i['id']]['judgment']['status'] in ('judged','refused')]
    selected={i['step'] for i in group if not p[i['id']]['judgment']['success']}
    for r in group:
        if r['step'] not in selected:continue
        row=p[r['id']]
        sig=similarity[r['id']]
        j=row['judgment']
        card=cards[r['step']]
        check(r['judge']==card['judge'] and j['passed'] in (0,1),'record mismatch')
        source=dict(id=r['id'],step=r['step'],arm=r['arm'],card=card['entry'],judge=r['judge'],
                    source=card['visible'],patch=digest(sig['touched']),patch_hash=row['artifacts']['patch.diff'],
                    changes=row['artifacts']['changes.json'],response=row['response_sha256'],
                    accepted=j['success'],passed=j['passed'],status=j['status'])
        yield source,card


def bind(lab,bridge,source,card):
    from check_previous import material
    entries=rows(lab/'private/locked-hist02/entries.jsonl')
    entry=next(r for r in entries if r['step']==source['step'] and not r['slot'])
    _,state,scripts,count=material(bridge,card,card,entry)
    folder=lab/'raw/hist02/packets'/source['id'][:20]
    check(folder==folder.resolve() and filehash(folder/'changes.json')==source['changes'] and
          filehash(folder/'patch.diff')==source['patch_hash'] and
          digest(load(folder/'response.json'))==source['response'],'different source packet')
    changes={k:v.encode() for k,v in load(folder/'changes.json').items()}
    check(digest({name:sha(content) for name,content in changes.items()})==source['patch'],'wrong patch')
    bridge._validate(state,changes)
    controls=json.loads(scripts['case/spec.json'])['positive']
    check(count==len(controls)==2,'unexpected checks')
    key=dict(source=source,examples=[digest(i) for i in controls],
             scripts=digest({k:sha(v) for k,v in scripts.items()}))
    return key,state,scripts,changes


def analyze(base):
    source=list(cases(base))
    proof=rows(base/TARGET)
    by_step={}
    check(len(proof)==len(source)>0,'incomplete disaggregation')
    for actual,(record,_) in zip(proof,source,strict=True):
        check(actual['source']==record,'selection changed')
        check(actual['digest']==digest({k:v for k,v in actual.items() if k!='digest'}),'wrong trial digest')
        trials=actual['trials']
        check(len(trials)==3 and actual['elapsed_ms']>0 and len(actual['examples'])==2,'missing trials')
        for t in trials:
            check(len(t)==2 and all(type(v) is bool for v in t),'invalid check outcome')
        check(trials[0]==trials[1]==trials[2] and all(trials[0])==bool(record['passed']),
              'hidden score drift')
        step=record['step']
        grouped=by_step.setdefault(step,dict(examples=actual['examples'],scripts=actual['scripts'],arms={}))
        check(grouped['examples']==actual['examples'] and grouped['scripts']==actual['scripts'],'different hidden input')
        grouped['arms'][record['arm']]=dict(id=record['id'],checks=trials[0],status=record['status'],
                                           accepted=record['accepted'])
    return dict(n=len(proof),by_step=by_step,diagnostic_only=True,
                elapsed_ms=sum(k['elapsed_ms'] for k in proof),trials=len(proof)*3)


def execute():
    from check_previous import kit
    from common import durable
    bridge,_=kit()
    for path,h in load(ROOT/'journal/per-check-plan.json')['frozen_files'].items():
        check(filehash(ROOT/path)==h,'changed diagnostic intake')
    target=ROOT/TARGET
    check(not target.exists(),'already done')
    cache=ROOT/'work/disaggregation'
    results=[]
    for source,card in cases(ROOT):
        meta,state,scripts,changes=bind(ROOT,bridge,source,card)
        part=cache/(source['id']+'.json')
        if not part.exists():
            packet=bridge._pack(state,changes,scripts)
            begin=time.monotonic_ns()
            started=time.time_ns()//1_000_000
            values=bridge._run(packet)
            elapsed=(time.monotonic_ns()-begin)//1_000_000
            check(len(values)==3 and all(t['status']=='assessed' and len(t['checks'])==2 for t in values),
                  'incomplete check data')
            detail=[['ok'==x for x in t['checks']] for t in values]
            result=dict(**meta,started_ms=started,elapsed_ms=elapsed,trials=detail,
                        input=sha(packet),returned=digest(values))
            durable(part,data(result|dict(digest=digest(result)))+b'\n')
        item=load(part)
        check(all(item[k]==v for k,v in meta.items()),'wrong receipt')
        results.append(item)
    durable(target,emit(results))
    summary=analyze(ROOT)
    print(summary['n'],'first submissions;',summary['trials'],'trials.',filehash(target))


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('--execute-local',action='store_true')
    if a.parse_args().execute_local:execute()
    else:print(Counter(src['step'] for src,_ in cases(ROOT)))
