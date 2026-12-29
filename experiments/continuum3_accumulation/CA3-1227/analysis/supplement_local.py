"""Офлайн-проверка сохранённой первой сдачи после закрытия ряда, без запросов к моделям."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':sys.path[:0]=[str(ROOT/'analysis'),str(ROOT/'lab')]
from common import durable
from facts import check,data,digest,emit,filehash,load
import supplement


def source(run):
    area=ROOT/'roles'/supplement.ROLES[run]
    sys.path.insert(0,str(area))
    import secondary
    check(Path(secondary.__file__).resolve()==area/'secondary.py','wrong examiner')
    return secondary


def conditions(card,digest_):
    return dict(closed=True,report_sha=digest_,task_sha=card['task'],judge_sha=card['judge'],
                visible_sha=card['visible'],snapshot_sha=card['snapshot'])


def preflight(run):
    cards,masks,focus,lock=supplement.binding(ROOT,run)
    api=source(run)
    if run=='hist02':
        for s in (1,2,53,121,199,200):
            panels,*_=api.authorize(s,**conditions(cards[s],lock))
            check(panels==masks[s],'preflight SQL mask mismatch')
    else:
        all_steps=api.steps()
        check(all_steps=={i:cards[i]['key'] for i in masks} and
              api.steps(assertions_only=True)=={i:all_steps[i] for i,m in masks.items() if m['assertions_only']},
              'preflight ESLint strict mask mismatch')
    print(run,len(masks),'steps',len(focus),'focus checks',lock,flush=True)
    return api


def measure(api,folder,job):
    record,mask,interest,edit,key=job
    rid=record['id']
    dest=folder/(rid+'.json')
    check(dest.resolve()==dest and dest.parent==folder,'unexpected receipt')
    if dest.exists():
        r=load(dest)
        supplement.verify(r,record,mask,interest,edit)
        return bool(r['calls'])
    changes=supplement.raw_edits(ROOT,record,edit)
    start=time.monotonic_ns()
    wall=time.time_ns()//1_000_000
    calls=0
    answer=None
    focus=None
    if record['status'] in ('judged','refused'):
        if record['run']=='hist02':
            args=dict(edit_sha=edit,**conditions(record,record['lock']))
            answer=api.check_step(record['step'],changes,**args)
            calls=2*len(mask)
            if interest:
                focus=api.check_focus(record['step'],changes,**args)
                calls+=2
        else:
            answer=[api.assess(key,changes) for _ in range(2)]
            calls=2
    r=dict(source=record,edit=edit,result=answer,focus=focus,calls=calls,utc_start_ms=wall,
           elapsed_ms=(time.monotonic_ns()-start)//1_000_000)
    r['link']=digest(r)
    supplement.verify(r,record,mask,interest,edit)
    durable(dest,data(r)+b'\n')
    return bool(calls)


def execute(run,threads):
    check(threads in (1,2,3),'up to three separate workers')
    journal=ROOT/'journal'/f'{run}-closed.json'
    target=ROOT/'export'/run/'secondary.jsonl'
    check(journal.is_file() and not target.exists(),'closed first submissions and new result only')
    api=preflight(run)
    jobs=list(supplement.selection(ROOT,run))
    folder=ROOT/'work'/'secondary'/run
    folder.mkdir(parents=True,exist_ok=True)
    check(folder.resolve()==folder,'unexpected receipt folder')
    index=[p[0]['id'] for p in jobs]
    check(len(index)==len(set(index)),'reused id')
    completed=0
    with ThreadPoolExecutor(max_workers=threads) as pool:
        # Ограниченное окно: при ошибке не выдаём очередь до конца.
        for start in range(0,len(jobs),threads*4):
            chunk=jobs[start:start+threads*4]
            completed+=sum(pool.map(lambda job:measure(api,folder,job),chunk))
            if start//(threads*4)%6==0:
                print(run,'covered',start+len(chunk),'of',len(index),'evaluated',completed,flush=True)
    out=[load(folder/(rid+'.json')) for rid in index]
    for (record,mask,interest,edit,_),r in zip(jobs,out,strict=True):
        supplement.verify(r,record,mask,interest,edit)
    durable(target,emit(out))
    print(run,len(out),completed,sum(r['calls'] for r in out),filehash(target))


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('run',choices=list(supplement.ROLES))
    a.add_argument('--execute-local',action='store_true')
    a.add_argument('--threads',type=int,default=1)
    args=a.parse_args()
    check(ROOT==Path.cwd() and sys.flags.isolated and sys.flags.dont_write_bytecode and sys.flags.utf8_mode
          and __debug__,'original lab and -IBS -X utf8 required')
    if args.execute_local:execute(args.run,args.threads)
    else:preflight(args.run)
