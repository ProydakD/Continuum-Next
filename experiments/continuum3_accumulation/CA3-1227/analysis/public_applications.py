"""Не выдаёт заданий. Новые публичные примеры только на проведённом материале."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import time

ROOT=Path.cwd().resolve()
if __name__=='__main__':sys.path[:0]=[str(ROOT/'analysis'),str(ROOT/'lab')]
from facts import check,data,digest,emit,filehash,load,rows,sha,uniq
from public_scoring import intake,inputs,assess,report,FOLDER,OUT,COORD
from public_tasks import SOURCES,topics
from check_previous import kit,material


def script(bridge,entries,scope,job):
    k,src=job['step'],job['earlier']
    here=scope[k][0]
    prior,_,topic,task=scope[src]
    _,state,files,n=material(bridge,prior,here,entries[k])
    spec=json.loads(files['case/spec.json'])
    check(spec['dialect']==topic['dialect'] and spec.get('rule')==topic['rule']and
          spec.get('configs',{})==topic['configs'],'wrong report')
    expected=ROOT/'roles/field_p02'/('rule_judge.py' if topic['rule']else 'judge.py')
    check(files['judge.py']==expected.read_bytes(),'uncalibrated rule runner')
    if job['mode']=='preserved_primary':
        check(n==job['n'] and not job['guard'],'wrong historic input')
    else:
        check(digest(task)==job['article'],'changed author inputs')
        if topic['rule']:
            expr=[dict(sql=v['sql'],state=v['expect'])for v in task['cases']]
            if job['guard']:
                expr.append(next(p for p in spec['positive'] if p['state']=='warning'))
        else:
            expr=[v['sql']for v in task['cases']]
        check(len(expr)==job['n']+int(job['guard']),'wrong number of cases')
        files['case/spec.json']=bridge.encode(dict(spec,positive=expr))
    return state,files


def edits(bridge,scope,job,state):
    card=scope[job['step']][0]
    observed=job['subject']
    if job['arm']=='input':
        changes={}
    elif job['arm']=='reference':
        _,target=bridge._card('after:'+card['key'])
        changes={name:bridge.read(target['files'][name]) for name in card['source_files']}
    else:
        packet=ROOT/'raw/hist02/packets'/observed['id'][:20]
        check(packet.resolve()==packet and filehash(packet/'patch.diff')==observed['patch'] and
              filehash(packet/'changes.json')==observed['edit'] and
              digest(load(packet/'response.json'))==observed['receipt'],'private proposal changed')
        changes={k:v.encode() for k,v in load(packet/'changes.json').items()}
    check(digest({name:sha(content)for name,content in changes.items()})==observed['changes'],'wrong patch')
    bridge._validate(state,changes)
    check(job['visible']==digest(state['files']),'changed snapshot')
    return changes


def bind(bridge):
    scope=intake(ROOT)
    entries={x['step']:x for x in rows(ROOT/'private/locked-hist02/entries.jsonl')if x['slot']==0}
    prepared={}
    for job in inputs(ROOT):
        key=job['step'],job['earlier'],job['mode']
        if key not in prepared:
            prepared[key]=script(bridge,entries,scope,job)
        state,files=prepared[key]
        changes=edits(bridge,scope,job,state)
        yield job,state,files,changes


def script_id(files):
    return digest({n:sha(b)for n,b in files.items()})


def trial(bridge,cache,job):
    source,state,files,changes=job
    path=cache/(digest(source)+'.json')
    if not path.exists():
        from common import durable
        started=time.time_ns()//1000000
        counter=time.monotonic_ns()
        packet=bridge._pack(state,changes,files)
        raw=bridge._run(packet)
        elapsed=(time.monotonic_ns()-counter)//1000000
        details=[dict(status=r['status'],observed=r.get('checks',[])) for r in raw]
        receipt=dict(source=source,script=script_id(files),payload=sha(packet),result=digest(raw),
                     started_ms=started,elapsed_ms=elapsed,trials=details)
        durable(path,data(dict(receipt,digest=digest(receipt)))+b'\n')
    record=load(path)
    check(record['script']==script_id(files),'incorrect test content')
    assess(record,source)
    return record


def main(args):
    from common import durable
    coordinates=ROOT/FOLDER/COORD
    if args.coordinates:
        original=ROOT/SOURCES
        check(not coordinates.exists() and emit(topics(ROOT))==original.read_bytes(),'wrong request')
        durable(coordinates,original.read_bytes())
        print('public metadata',filehash(coordinates))
        return
    bridge,_=kit()
    tasks=list(bind(bridge))
    print(len(tasks),'bound test inputs',digest([(p[0],script_id(p[2]))for p in tasks]),flush=True)
    target=ROOT/FOLDER/OUT
    if args.verify:
        for record,(job,_,files,_) in zip(rows(target),tasks,strict=True):
            check(record['source']==job and record['script']==script_id(files),'incorrect local evidence')
        print('recalculated',report(ROOT)['by_mode'])
        return
    if not args.execute_local:return
    gate=load(ROOT/'journal/public-cases-applied-plan.json')
    for f,h in gate['frozen_files'].items():
        check(filehash(ROOT/f)==h,'changed input '+f)
    check(not target.exists(),'already done')
    cache=ROOT/'work/public-cases'
    cache.mkdir(exist_ok=True)
    check(cache.resolve()==cache,'not a real directory')
    with ThreadPoolExecutor(max_workers=args.threads) as pool:
        out=[]
        for i,v in enumerate(pool.map(lambda p:trial(bridge,cache,p),tasks),1):
            out.append(v)
            if i%20==0:print('checked',i,flush=True)
    durable(target,emit(out))
    summary=report(ROOT)
    print(summary['bindings'],summary['executions'],summary['by_mode'],filehash(target))


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    m=a.add_mutually_exclusive_group()
    m.add_argument('--execute-local',action='store_true')
    m.add_argument('--verify',action='store_true')
    m.add_argument('--coordinates',action='store_true')
    a.add_argument('--threads',type=int,choices=[1,2],default=1)
    main(a.parse_args())
