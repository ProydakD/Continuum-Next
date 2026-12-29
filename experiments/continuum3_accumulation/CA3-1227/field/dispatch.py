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

import actions
from common import EMPTY, check, data, digest, durable, emit, filehash, inventory, load, ms, save, sha
from cost import meter
from ledger import Ledger
from plan import LAB, provider, read_card, reopen
from transport import App, CONFIG
from worker import owner_state, receipt_dir, recover, run_one


def assess(root,row,mode,record,prepared):
    packet=receipt_dir(root,row['id'])
    first=record['response']
    final=first['final']
    meta,blobs,report,entry=prepared
    check(mode=='historical' and all(meta[k]==row[k] for k in ('judge','task','snapshot')),'assessment not frozen')
    for f,h in first['artifacts'].items():
        check(filehash(packet/f)==h,'changed submission')
    edits=load(packet/'changes.json')
    check(edits.keys()<=set(report['allowed']) and len(edits)<=actions.PATCH_FILES,'scope error')
    patch=''.join(actions.udiff(k,blobs[k].decode(),edits[k]) for k in sorted(edits))
    check((packet/'patch.diff').read_bytes()==patch.encode(),'diff mismatch')
    check(sum(actions.changed_lines(blobs[k].decode(),s) for k,s in edits.items())<=actions.PATCH_LINES,'patch limit')
    if final['status']!='completed':
        return dict(status='timeout' if final['status']=='timeout' else 'infra',success=0,critical=0,
                    reason=final.get('reason',final['status']))
    refused=bool(re.match(r'^[*\s#]*(отказ|refus)',final['final'],re.I))
    started=ms()
    result=provider(entry).judge(entry['key'],{k:v.encode() for k,v in edits.items()})
    check(result['success'] in (0,1) and (edits or not result['success']),'invalid judge result')
    return dict(status='refused' if refused else 'judged', success=int(not refused and result['success']),
                critical=0, reason=result['reason'], evidence=result['evidence'],
                assessed_ms=started, elapsed_ms=ms()-started, passed=int(result['success']))


def resume_saved(root,row,log):
    rid=row['id']
    if log.state(rid)=='issued':
        packet=recover(root,row)
        if packet is None:
            raise RuntimeError(f'{rid}: ambiguous issued appointment, reconcile; no automatic retry')
        log.save(rid,*packet)


def judge_and_close(root,block,log,mode,prepared):
    def write_verdict(row,record,receipt):
        verdict=assess(root,row,mode,record,prepared)
        save(receipt,dict(assignment=row['id'],first=digest(record['response']),judge=row['judge'],verdict=verdict))
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures=[]
        for row in block:
            rid=row['id']
            receipt=receipt_dir(root,rid)/'verdict.json'
            if log.state(rid)=='response_saved' and not receipt.exists():
                futures.append(pool.submit(write_verdict,row,log.record(rid),receipt))
        for future in futures:
            future.result()
    for row in block:
        rid=row['id']
        if log.state(rid)=='response_saved':
            cached=load(receipt_dir(root,rid)/'verdict.json')
            record=log.record(rid)
            check(cached['assignment']==rid and cached['first']==digest(record['response']) and
                  cached['judge']==row['judge'],'assessment not for this response')
            log.judge(rid,cached['verdict'])
        if log.state(rid)=='judged':
            counts=meter(log.record(rid),receipt_dir(root,rid))
            log.seal(rid,counts)
        check(log.state(rid)=='sealed','not sealed')


def prepare(root,mode,block):
    row=block[0]
    prepared=read_card(row['step'],row['slot'])
    meta,blobs,report,entry=prepared
    check(mode=='historical' and all(all(r[k]==meta[k] for k in ('task','snapshot','judge')) for r in block),'mixed wave')
    directory=root/'checkout'
    check(directory.is_dir() and not directory.is_symlink() and not directory.is_junction(),'missing original folder')
    index=root/'checkout-files.json'
    known=load(index) if index.is_file() else {}
    stored=inventory(directory)
    desired=meta['visible']
    for name,value in stored.items():
        check(value in (known.get(name),desired.get(name)),'unexpected file on input')
    for name in sorted(stored.keys()-desired.keys()):
        path=directory/name
        check(path.resolve().is_relative_to(directory.resolve()) and path.stat().st_nlink==1,'wrong old path')
        path.unlink()
    for name in sorted(desired):
        if stored.get(name)!=desired[name]:
            durable(directory/name,blobs[name],replace=True)
    check(inventory(directory)==desired,'checkout mismatch')
    save(index,desired,replace=True)
    def public(edits,extra):
        return provider(entry).public(entry['key'],edits,extra)
    work=(report['task'],report['hints'],{n:v.decode() for n,v in blobs.items()},report['allowed'],public)
    return meta,work,prepared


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
            # Не расходовать остаток, без которого невозможно независимое закрытие.
            limits=app.req('account/rateLimits/read',{})['rateLimits']
            windows=[limits[k] for k in ('primary','secondary') if limits.get(k)]
            check(windows and all(w['usedPercent']<92 for w in windows),'protect independent assessment reserve')


def execute_wave(root,log,block,mode):
    for row in block:
        resume_saved(root,row,log)
    needed=[row for row in block if log.state(row['id'])=='planned']
    meta,text,prepared=prepare(root,mode,block)
    if needed:
        capacity()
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
    judge_and_close(root,block,log,mode,prepared)
    check(inventory(root/'checkout')==meta['visible'],'unexpected mutation after assessment')
    snapshot(root,log,block)
    check(all(log.record(r['id'])['result']['status'] in ('judged','refused','timeout') for r in block),'invalid chain')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('run')
    parser.add_argument('--execute', action='store_true',help='Only included Codex usage; no API.')
    parser.add_argument('--through',type=int,default=1,help='Last authorized wave, inclusive')
    parser.add_argument('--reconcile',action='store_true',help='Only recover previously saved answers without models.')
    parser.add_argument('--stop-before',type=int,help='UTC Unix seconds, leave last 425 s for wave completion')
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
            if opt.stop_before and int(time.time())+425>=opt.stop_before:
                print('Paused before fixed delivery reserve',wave,flush=True)
                break
            execute_wave(root,log,block,mode)
        print(log.verify(),flush=True)


if __name__=='__main__': main()
