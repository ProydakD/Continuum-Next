"""Исполнять только из конкретного замороженного каталога. Без --execute не создаёт запросов."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import itertools
from pathlib import Path
import re
import secrets
import sys
import tempfile
import time

from actions import FILE_NAMES
import box
from common import EMPTY, check, data, digest, durable, emit, filehash, inventory, load, ms, save, sha
from cost import meter
from ledger import Ledger
from plan import LAB, card_path, read_card, reopen
from transport import App, CONFIG
from worker import owner_state, receipt_dir, recover, run_one


def assess(root, row, mode, record):
    packet=receipt_dir(root,row['id'])
    first=record['response']
    final=first['final']
    case=card_path(mode,row['step'],row['slot'])
    check(sha((case/'hidden.py').read_bytes())==row['judge'],'assessment not frozen')
    files={p.name:p.read_bytes().decode('utf8') for p in (case/'visible').iterdir()}
    check(files.keys()==FILE_NAMES,'case paths')
    for f,h in first['artifacts'].items():
        check(filehash(packet/f)==h,'changed submission')
    files['streams.py']=(packet/'streams.py').read_bytes().decode('utf8')
    if final['status']!='completed':
        return dict(status='timeout' if final['status']=='timeout' else 'infra',success=0,critical=0,
                    reason=final.get('reason',final['status']))
    refused=bool(re.match(r'^[*\s#]*(отказ|refus)',final['final'],re.I))
    result=box.evaluate(case,files,final['final'],refused,mode)
    if mode!='refusal' and files['streams.py']==(case/'visible/streams.py').read_bytes().decode():
        check(not result['success'],'test accepts unchanged source')
    return result


def resume_saved(root,row,log):
    rid=row['id']
    if log.state(rid)=='issued':
        packet=recover(root,row)
        if packet is None:
            raise RuntimeError(f'{rid}: ambiguous issued appointment, reconcile; no automatic retry')
        log.save(rid,*packet)


def judge_and_close(root,row,log,mode):
    rid=row['id']
    if log.state(rid)=='response_saved':
        judgment=assess(root,row,mode,log.record(rid))
        log.judge(rid,judgment)
    if log.state(rid)=='judged':
        counts=meter(log.record(rid),receipt_dir(root,rid))
        log.seal(rid,counts)
    check(log.state(rid)=='sealed','not sealed')


def prepare(root,mode,block):
    row=block[0]
    meta=read_card(mode,row['step'],row['slot'])
    case=card_path(mode,row['step'],row['slot'])
    check(all(all(r[k]==meta[k] for k in ('task','snapshot','judge')) for r in block),'mixed wave')
    directory=root/'checkout'
    check(directory.is_dir() and not directory.is_symlink() and not directory.is_junction(),'missing original folder')
    check(inventory(directory).keys()<=FILE_NAMES,'unexpected files')
    for name in sorted(FILE_NAMES):
        durable(directory/name,(case/'visible'/name).read_bytes(),replace=True)
    check(inventory(directory)==meta['visible'],'checkout mismatch')
    return meta,(case/'task.txt').read_bytes().decode('utf8')


def snapshot(root,log,block):
    alias=root.name
    dest=LAB/'journal'/f"{alias}-{block[0]['wave']:03}.json"
    out=log.anchor()
    if dest.exists():
        check(load(dest)==out,'divergent wave commit')
    else:
        save(dest,out)
    durable(root/'sealed.jsonl',emit(log.results()),replace=True)
    print(time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),alias,'wave',block[0]['wave'],
          'step/slot',block[0]['step'],block[0]['slot'],'sealed',len(log.results()),'head',out['head'][:12],flush=True)


def capacity():
    with tempfile.TemporaryDirectory(dir=LAB/'work',prefix='gate') as tmp:
        with App(Path(tmp)/'client',timeout=75) as app:
            check(app.available()=={'ordinary':True,'reached':False,'has_margin':True},'included capacity not assured')
            check(app.model_ready(),'model not available')


def execute_wave(root,log,block,mode):
    for row in block:
        resume_saved(root,row,log)
    needed=[row for row in block if log.state(row['id'])=='planned']
    if needed:
        capacity()
        meta,text=prepare(root,mode,block)
        with ThreadPoolExecutor(max_workers=len(needed)) as pool:
            jobs={}
            for row in needed:
                parent=row['parent']
                initial=owner_state(root,parent)
                logical=EMPTY if parent is None else log.snapshot(log.record(parent)['after'])
                rid=row['id']
                issue=dict(assignment=rid,task=row['task'],snapshot=row['snapshot'],judge=row['judge'],
                           visible=meta['visible'],session=secrets.token_hex(10),started_ms=ms(),
                           model=CONFIG['model'],effort=CONFIG['reasoning_effort'],fork_turns=CONFIG['fork_turns'])
                log.issue(rid,issue,logical,initial)
                jobs[pool.submit(run_one,root,row,issue,text,logical,initial)]=row
            errors=[]
            for future in as_completed(jobs):
                row=jobs[future]
                try:
                    check(future.result()==row['id'],'unknown response')
                    resume_saved(root,row,log)
                except Exception as exc:
                    errors.append((row['id'],type(exc).__name__,str(exc)[:240]))
            if errors: raise RuntimeError(errors)
        check(inventory(root/'checkout')==meta['visible'],'unexpected mutation between arms')
    check(all(log.state(r['id']) in ('response_saved','judged','sealed') for r in block),'waiting for first responses')
    # Ключи и оценки доступны судьям только после неизменяемой сдачи всеми участниками волны.
    for row in block:
        judge_and_close(root,row,log,mode)
    snapshot(root,log,block)
    check(all(log.record(r['id'])['result']['status'] in ('judged','refused','timeout') for r in block),'invalid chain')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('run')
    parser.add_argument('--execute', action='store_true',help='Only included Codex usage; no API.')
    parser.add_argument('--through',type=int,default=1,help='Last authorized wave, inclusive')
    parser.add_argument('--reconcile',action='store_true',help='Only recover previously saved answers without models.')
    opt=parser.parse_args()
    check(opt.run.isascii() and opt.run.isalnum() and not(opt.execute and opt.reconcile),'arguments')
    design,plan=reopen(opt.run)
    mode=design['mode']
    root=LAB/'raw'/opt.run
    anchors=sorted((LAB/'journal').glob(f'{opt.run}-[0-9][0-9][0-9].json'))
    check(anchors,'missing anchor')
    with Ledger(root/'ledger.sqlite',plan,anchor=load(anchors[-1]),resume=True) as log:
        print(log.verify(),flush=True)
        for wave,items in itertools.groupby(plan,key=lambda r:r['wave']):
            block=list(items)
            if all(log.state(r['id'])=='sealed' for r in block):
                check(all(log.record(r['id'])['result']['status'] in ('judged','refused','timeout') for r in block),'chain paused')
                if not (LAB/'journal'/f'{opt.run}-{wave:03}.json').exists():
                    snapshot(root,log,block)
                continue
            if opt.reconcile:
                for row in block:
                    if log.state(row['id'])=='issued' and (receipt_dir(root,row['id'])/'response.json').exists():
                        resume_saved(root,row,log)
                if all(log.state(r['id']) in ('response_saved','judged','sealed') for r in block):
                    execute_wave(root,log,block,mode)
            if not opt.execute or wave>opt.through:
                print('Next barrier:',wave,[(r['id'][:10],log.state(r['id'])) for r in block],flush=True)
                break
            execute_wave(root,log,block,mode)
        print(log.verify(),flush=True)


if __name__=='__main__': main()
