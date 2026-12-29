"""Технические локальные повторы на закрытых (не прерванных) первых решениях. Без модели."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import sys
import time

ROOT=Path.cwd().resolve()
if __name__=='__main__':sys.path[:0]=[str(ROOT/'analysis'),str(ROOT/'lab')]
from facts import check,data,digest,emit,filehash,load,rows,sha
from boundary_grid import (REG,RAW,TYPES,LANDMARKS,coordinates,specifications,
                           selected,inspect_record,report)
from public_scoring import intake
from public_applications import edits,script_id
from check_previous import kit,material


def upsert(frozen,new):
    fmt=(r'INSERT INTO (\w+) \((\w+),( ?)(\w+)\) VALUES \((\d+),( ?)(\d+)\) '
         r'ON CONFLICT \((\w+)\) DO UPDATE SET (\w+)( ?= ?)EXCLUDED\.(\w+)(;?)')
    samples=(frozen[1],new[1])
    table={}
    groups=[]
    for statement in samples:
        match=re.fullmatch(fmt,statement)
        check(match,'unexpected input grammar')
        name,k,left,v,x,right,y,target,updated,eq,ref,sc=match.groups()
        check(k==target and v==updated==ref,'not a matched identifier')
        groups.append((name,(k,v),(x,y),left,right,eq,sc))
    for code in coordinates(74):
        name,(k,v),(x,y),first,second,eq,sc=[groups[int(t)][i]for i,t in enumerate(code)]
        table[code]=(f'INSERT INTO {name} ({k},{first}{v}) VALUES ({x},{second}{y}) '
                     f'ON CONFLICT ({k}) DO UPDATE SET {v}{eq}EXCLUDED.{v}{sc}')
    return table,{'primary_2':samples[0],'complaint_2':samples[1]}


def updating(frozen,new):
    fmt=(r'CREATE TABLE (\w+) \((\w+) (TIMESTAMP|DATETIME) (NULL )?DEFAULT NOW(\(\))? '
         r'ON UPDATE NOW(\(\))?\)(;?)')
    samples={'primary_1':frozen[0],'primary_2':frozen[1],'complaint_1':new[0]}
    names=[re.fullmatch(fmt,v).groups()[:2]for v in samples.values()]
    table={}
    for code in coordinates(167):
        idx,t,omit,init,change,end=map(int,code)
        name,col=names[idx]
        dtype=('TIMESTAMP','DATETIME')[t]
        null=('NULL ','')[omit]
        table[code]=(f'CREATE TABLE {name} ({col} {dtype} {null}DEFAULT NOW'+
                     '()'*init+' ON UPDATE NOW'+'()'*change+')'+';'*end)
    return table,samples


def series(topic,frozen,new):
    table,anchors=(upsert if topic==74 else updating)(frozen,new)
    check({name:table[code] for name,code in LANDMARKS[topic].items()}==anchors,'bad endpoint')
    check(len(set(table.values()))==len(coordinates(topic)),'aliased factor')
    return table


# Только в контейнере bridge_p02. Ни текста исключения, ни трассы, ни содержимого исходника.
MONITOR="""import json, sys, warnings
from pathlib import Path
warnings.filterwarnings('ignore')
sys.path[:0]=[str(Path('src').resolve()),'/tmp/deps']
phase='import'
try:
    from sqlfluff.core import Linter
    phase='init'
    worker=Linter(dialect=dialect)
    for phase,text,expected in [('positive','SELECT title FROM books',True),
                               ('negative','SELECT title FROM (',False),('complaint',example,True)]:
        result=worker.parse_string(text)
        tree=result.tree if hasattr(result,'tree') else result[0]
        errors=result.violations if hasattr(result,'violations') else result[1]
        ok=not errors and tree is not None and tree.raw==text and not list(tree.recursive_crawl('unparsable'))
        if ok!=expected:
            status=[phase,'unexpected']
            break
    else:
        status=['finished','ok']
except Exception as exc:
    name=type(exc).__name__
    status=[phase,name if name in kinds else 'other']
print('MONITOR:'+json.dumps(status))
"""


def prepare(bridge):
    scope=intake(ROOT)
    entries={x['step']:x for x in rows(ROOT/'private/locked-hist02/entries.jsonl')if x['slot']==0}
    prepared={}
    for (step,arm),source in selected(ROOT).items():
        topic=source['earlier']
        if step not in prepared:
            prior,_,metadata,task=scope[topic]
            _,state,files,n=material(bridge,prior,scope[step][0],entries[step])
            spec=json.loads(files['case/spec.json'])
            check(spec['dialect']==metadata['dialect'] and not metadata['rule'] and
                  files['judge.py']==(ROOT/'roles/field_p02/judge.py').read_bytes() and
                  n==len(spec['positive'])==2,'wrong task')
            new=[s['sql']for s in task['cases']]
            if topic==24:
                check(spec['dialect']=='postgres' and len(new)==1,'wrong public control')
                head=f'kinds={TYPES!r}\ndialect={spec["dialect"]!r}\nexample={new[0]!r}\n'
                grid={'monitor':new[0]}
                programs={'case/extra.py':(head+MONITOR).encode()}
            else:
                grid=series(topic,spec['positive'],new)
                programs=files
            prepared[step]=state,programs,grid,spec
        state,programs,grid,spec=prepared[step]
        changes=edits(bridge,scope,source,state)
        for job in specifications(source):
            expr=[grid[k] for k in job['keys']] if topic!=24 else [grid['monitor']]
            tests=dict(programs)
            if topic!=24:tests['case/spec.json']=bridge.encode(dict(spec,positive=expr))
            plan=dict(job,script=script_id(tests),expressions=[sha(s.encode())for s in expr])
            yield plan,state,changes,tests


def parse_stage(raw):
    check(len(raw)==1,'diagnostic count')
    result=raw[0]
    if result['status']=='test' and not result['exit']:
        parts=[s[8:] for s in result['output'].splitlines() if s.startswith('MONITOR:')]
        if len(parts)==1:return json.loads(parts[0])
    return ['unavailable','unknown']


def trial(bridge,cache,job):
    from common import durable
    plan,state,changes,tests=job
    token=digest(plan)
    path=cache/(token+'.json')
    if not path.exists():
        start=time.time_ns()//1000000
        clock=time.monotonic_ns()
        payload=bridge._pack(state,changes,tests)
        raw=bridge._run(payload)
        elapsed=(time.monotonic_ns()-clock)//1000000
        if plan['test']=='stage':
            result=parse_stage(raw)
        else:
            result=[dict(status=v['status'],observed=v.get('checks',[])) for v in raw]
        receipt=dict(job=token,script=plan['script'],result=result,payload=sha(payload),report=digest(raw),
                     start_ms=start,duration_ms=elapsed)
        receipt['digest']=digest(receipt)
        inspect_record(plan,receipt)
        durable(path,data(receipt)+b'\n')
    record=load(path)
    inspect_record(plan,record)
    return record


def check_gate(name):
    for path,sig in load(ROOT/'journal'/('boundary-'+name+'.json'))['frozen_files'].items():
        check(filehash(ROOT/path)==sig,'changed input '+path)


def main(args):
    from common import durable
    check_gate('design')
    bridge,_=kit()
    tasks=list(prepare(bridge))
    content=emit([job[0]for job in tasks])
    check(len(tasks)==252 and len({digest(job[0])for job in tasks})==len(tasks),'coverage')
    print('bound',len(tasks),sha(content),flush=True)
    spec=ROOT/REG
    out=ROOT/RAW
    if args.prepare:
        check(not spec.exists(),'already prepared')
        durable(spec,content)
        return
    check_gate('inputs')
    check(spec.read_bytes()==content,'changed grid')
    if not args.execute_local:
        print('verified',report(ROOT)['containers'])
        return
    check(not out.exists(),'already executed')
    cache=ROOT/'work/boundary-grid'
    cache.mkdir(exist_ok=True)
    check(cache.resolve()==cache,'not a real directory')
    with ThreadPoolExecutor(max_workers=args.threads) as pool:
        items=[]
        for i,v in enumerate(pool.map(lambda p:trial(bridge,cache,p),tasks),1):
            items.append(v)
            if i%24==0:print('checked',i,flush=True)
    durable(out,emit(items))
    stats=report(ROOT)
    print(stats['containers'],stats['executions'],stats['duration_ms'],filehash(out))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    m=parser.add_mutually_exclusive_group()
    m.add_argument('--execute-local',action='store_true')
    m.add_argument('--prepare',action='store_true')
    parser.add_argument('--threads',type=int,choices=[1,2],default=1)
    main(parser.parse_args())
