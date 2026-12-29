"""Одноразовые дополнительные проверки с двумя опечатанными повторами на неизменных байтах."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':sys.path[:0]=[str(ROOT/'analysis'),str(ROOT/'lab')]
from common import durable
from facts import check,data,digest,emit,filehash,load
import probe_quality as q


def preflight(run):
    _,masks,lock=q.binding(ROOT,run)
    area=ROOT/'roles'/q.ROLES[run]
    sys.path.insert(0,str(area))
    import secondary
    check(Path(secondary.__file__).resolve()==area/'secondary.py','wrong examiner')
    if run=='hist02':
        secondary.check_registry(load(area/'REGISTER.json'))
        import p02_review
        p02_review.bound()
    else:
        secondary.p.check_sums()
        seal,_=secondary.p.register()
        secondary.engine(seal)
    print(run,sum(m['selected'] for m in masks.values()),'of',len(masks),lock,flush=True)
    return secondary


def once(api,folder,link,mask,edit,key,changes,attempt):
    path=folder/(link['id']+'.'+str(attempt)+'.json')
    check(path.resolve()==path and path.parent==folder,'unexpected receipt')
    signature=digest(dict(source=link,edit=edit,attempt=attempt))
    if path.exists():
        r=load(path)
    else:
        start=time.monotonic_ns()
        stamp=time.time_ns()//1_000_000
        answer=api.assess(key,changes.copy())
        r=dict(assignment=signature,answer=answer,utc_start_ms=stamp,
               elapsed_ms=(time.monotonic_ns()-start)//1_000_000)
        r['link']=digest(r)
        durable(path,data(r)+b'\n')
    check(r['assignment']==signature and r['link']==digest({k:v for k,v in r.items() if k!='link'}),
          'attempt mismatch')
    q.verify_answer(r['answer'],mask['tags'])
    return r


def measure(api,folder,job):
    record,mask,edit,key=job
    rid=record['id']
    dest=folder/(rid+'.json')
    check(dest.resolve()==dest and dest.parent==folder,'unexpected source')
    changes=q.raw_edits(ROOT,record,edit)
    if dest.exists():
        r=load(dest)
    else:
        calls=[once(api,folder,record,mask,edit,key,changes,n) for n in (1,2)] if q.required(record) else []
        r=dict(source=record,edit=edit,answers=[v['answer'] for v in calls],
               elapsed_ms=sum(v['elapsed_ms'] for v in calls),times=[v['utc_start_ms'] for v in calls],
               receipts=[v['link'] for v in calls],durations=[v['elapsed_ms'] for v in calls])
        r['link']=digest(r)
        q.verify(r,record,mask,edit)
        durable(dest,data(r)+b'\n')
    q.verify(r,record,mask,edit)
    return bool(r['answers'])


def execute(run,threads):
    check(threads in (1,2,3),'up to three workers')
    target=ROOT/'export'/run/'probe-quality.jsonl'
    check((ROOT/'journal'/f'{run}-closed.json').is_file() and not target.exists(),'require closed new run')
    jobs=list(q.selection(ROOT,run))
    api=preflight(run)
    folder=ROOT/'work'/'probe-quality'/run
    folder.mkdir(parents=True,exist_ok=True)
    check(folder.resolve()==folder,'unexpected work directory')
    ids=[job[0]['id'] for job in jobs]
    check(len(ids)==len(set(ids)),'reused id')
    completed=0
    with ThreadPoolExecutor(max_workers=threads) as pool:
        for start in range(0,len(jobs),threads*4):
            chunk=jobs[start:start+threads*4]
            completed+=sum(pool.map(lambda job:measure(api,folder,job),chunk))
            if start//(threads*4)%4==0:
                print(run,'covered',start+len(chunk),'of',len(jobs),'evaluated',completed,flush=True)
    out=[load(folder/(rid+'.json')) for rid in ids]
    for (record,mask,edit,_),r in zip(jobs,out,strict=True):
        q.verify(r,record,mask,edit)
    durable(target,emit(out))
    print(run,len(out),completed,sum(len(r['answers']) for r in out),filehash(target))


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('run',choices=list(q.ROLES))
    a.add_argument('--execute-local',action='store_true')
    a.add_argument('--threads',type=int,default=1)
    args=a.parse_args()
    check(Path.cwd()==ROOT and sys.flags.isolated and sys.flags.dont_write_bytecode and sys.flags.utf8_mode
          and sys.flags.no_site and __debug__,'original lab and -IBS -X utf8 required')
    if args.execute_local:execute(args.run,args.threads)
    else:preflight(args.run)
