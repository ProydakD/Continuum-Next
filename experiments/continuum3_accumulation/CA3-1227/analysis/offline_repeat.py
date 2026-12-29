"""Повтор автоматической приёмки неизменённых первых сдач. Только чтение замороженного пакета."""
from __future__ import annotations

import argparse
from collections import Counter
import itertools
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':
    sys.path.insert(0,str(ROOT/'analysis'))
from facts import check,data,digest,emit,filehash,load,rows,uniq
from rejudge import project

ORDER=('cal1','ref1','dev1','hist02','hist05')


def report(root,run):
    source=root/'export'/run
    path=source/'repeat.jsonl'
    if not path.is_file():return None
    original=uniq(rows(source/'primary.jsonl'))
    plan=uniq(rows(root/'reg'/run/'plan.jsonl'))
    attempts=rows(path)
    check(uniq(attempts).keys()==original.keys(),'repeat not complete')
    counts=Counter()
    diffs=[]
    total=0
    for a in attempts:
        rid=a['id']
        r=original[rid]
        check(a['run']==run and a['response']==r['response_sha256'] and
              a['patch']==r['artifacts']['patch.diff'] and a['judge']==plan[rid]['judge'] and
              a['digest']==digest({k:v for k,v in a.items() if k!='digest'}),'repeat link')
        check(r['started_ms']<a['utc_start_ms'] and type(a['process_ms']) is int and a['process_ms']>=0,
              'invalid recheck time')
        old=project(r['judgment'],True)
        same=old==a['verdict']
        executed='tests' in a['verdict'] or 'passed' in a['verdict']
        check(same==a['same'] and executed==a['checked_submission'],'repeat mismatch')
        counts['compared']+=1
        counts['evaluated']+=executed
        counts['receipt_only']+=not executed
        counts['same']+=same
        counts['identical_success']+=old['success']==a['verdict']['success']
        counts['identical_status']+=old['status']==a['verdict']['status']
        total+=a['process_ms']
        if not same:diffs.append(dict(id=rid,previous=old,repeated=a['verdict']))
    return dict(counts=counts,differences=diffs,sha256=filehash(path),elapsed_sum_ms=total,
                started=min(t['utc_start_ms'] for t in attempts),
                through=max(t['utc_start_ms']+t['process_ms'] for t in attempts))


def row(run,record,entry,mode,assess,prepared):
    rid=record['id']
    started=time.time_ns()//1_000_000
    timer=time.monotonic_ns()
    packet=ROOT/'raw'/run/'packets'/rid[:20]
    check(packet.resolve()==packet and packet.relative_to(ROOT).as_posix()==record['source'],'wrong packet')
    response=load(packet/'response.json')
    check(response['assignment']==rid and digest(response)==record['response_sha256'] and
          response['artifacts']==record['artifacts'],'response integrity')
    for name,value in response['artifacts'].items():
        path=packet/name
        check(path.parent==packet and path.resolve()==path and filehash(path)==value,'primary artifact drift')
    args=[ROOT/'raw'/run,entry,mode,dict(response=response)]
    if mode=='historical':args.append(prepared)
    verdict=assess(*args)
    left=project(record['judgment'],True)
    right=project(verdict,False)
    result=dict(run=run,id=rid,utc_start_ms=started,process_ms=(time.monotonic_ns()-timer)//10**6,
                response=record['response_sha256'],patch=record['artifacts']['patch.diff'],judge=entry['judge'],
                checked_submission='reports' in verdict or 'passed' in verdict,
                same=left==right,verdict=right)
    return dict(**result,digest=digest(result))


def repeat(run):
    check(sys.flags.isolated and sys.flags.dont_write_bytecode and sys.flags.utf8_mode,'use -IB -X utf8')
    check(ROOT==Path.cwd() and (ROOT/'private').is_dir() and (ROOT/'raw').is_dir(),'local lab only')
    path=ROOT/'export'/run
    check((ROOT/'journal'/f'{run}-closed.json').is_file() or run in ('cal1','ref1'),'series not closed')
    check(not (path/'repeat.jsonl').exists(),'repeat already recorded')
    check(load(path/'attestation.json')['prefix_sha256']==filehash(path/'primary.jsonl'),'unsealed observations')
    gate=load(ROOT/'journal'/f'freeze-{run}.json')
    for k,v in gate['files'].items():
        f=ROOT/'reg'/run/k
        check(f.resolve()==f and f.is_relative_to(ROOT/'reg'/run) and filehash(f)==v,'engine drift')
    sys.path.insert(0,str(ROOT/'reg'/run/'engine'))
    from common import durable
    from dispatch import assess
    from plan import reopen, read_card
    config,assignment=reopen(run)
    mode=config['mode']
    storage=ROOT/'work'/'replayed'/run
    storage.mkdir(parents=True,exist_ok=True)
    records=uniq(rows(path/'primary.jsonl'))
    evaluated=[]
    for wave,block in itertools.groupby(assignment,key=lambda x:x['wave']):
        chunk=[t for t in block if t['id'] in records]
        if not chunk:continue
        prepared=None
        if mode=='historical':
            prepared=read_card(chunk[0]['step'],chunk[0]['slot'])
        for t in chunk:
            rid=t['id']
            dest=storage/(rid+'.json')
            if dest.exists():
                raw=load(dest)
                check(raw['id']==rid and raw['digest']==digest({k:v for k,v in raw.items() if k!='digest'}),
                      'partial replay mismatch')
            else:
                raw=row(run,records[rid],t,mode,assess,prepared)
                durable(dest,data(raw)+b'\n')
            evaluated.append(raw)
        if wave%20==0:print(run,'rechecked',len(evaluated),flush=True)
    check(set(records)==set(uniq(evaluated)),'missing repeats')
    durable(path/'repeat.jsonl',emit(evaluated))


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('run',choices=ORDER)
    cli.add_argument('--execute-local',action='store_true',help='остановленная лаборатория, Docker, один процесс, нет моделей')
    opt=cli.parse_args()
    if opt.execute_local:repeat(opt.run)
    assessment=report(ROOT,opt.run)
    check(assessment,'no saved check')
    print(opt.run,assessment['counts'],'differences',len(assessment['differences']),assessment['sha256'])
