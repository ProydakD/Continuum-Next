"""Дополнительная оценка сохранённых патчей, не меняет основной приёмки."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import json
from pathlib import Path
import random
import secrets
import subprocess
import sys
import time
sys.path.insert(0,'lab')
from common import load,rows,filehash,sha,check,data,save,ms,durable,emit,digest

S1=Path('roles/red_team_design')
CODE=S1/'score_supplement.py'
ROOT=Path('export/dev1')
SECRET=Path('private/supplement')
OUT=ROOT/'s1'


def verify_inputs():
    gate=load('journal/dev1-s1.json')
    for f,h in gate['frozen_files'].items():
        check(filehash(f)==h,'changed layer')
    spec=load(S1/'s1.freeze.json')
    check(all(filehash(S1/p)==h for p,h in spec['layer'].items()),'supplementary code mismatch')
    return spec['inputs'],dt.datetime.fromisoformat(gate['utc']).timestamp()*1000


def run_trial(job):
    token=job['alias']
    target=SECRET/(token+'.json')
    receipt=OUT/(token+'.json')
    if receipt.is_file():
        record=load(receipt)
        check(record['payload']==filehash(target) and record['alias']==token,'earlier receipt mismatch')
        return record
    before=ms()
    proc=subprocess.run([sys.executable,'-IB','-X','utf8',str(CODE),'--blind'],input=target.read_bytes(),
                        capture_output=True,timeout=140)
    duration=ms()-before
    if proc.returncode or proc.stderr.strip():
        incident=SECRET/(token+'-infra-'+str(before)+'.json')
        save(incident,dict(code=proc.returncode,ms=duration,scrubbed=sha(proc.stdout+proc.stderr)))
        raise RuntimeError('invalid blind assessment: '+token)
    report=json.loads(proc.stdout)
    check(job['case']==report['case'] and report['sha256']==job['sha256'] and
          report['script_sha256']==job['criterion'],'wrong blind inputs')
    record=dict(alias=token,execution_ms=duration,payload=filehash(target),raw_stdout=sha(proc.stdout),report=report)
    save(receipt,record)
    return record


def pack():
    spec,locked=verify_inputs()
    planned={p['id']:p for p in rows('reg/dev1/plan.jsonl')}
    jobs=[]
    if (SECRET/'tickets.jsonl').is_file():
        return rows(SECRET/'tickets.jsonl')
    stamp=load(ROOT/'attestation.json')
    source=rows(ROOT/'primary.jsonl')
    check(stamp['prefix_sha256']==sha(emit(source)),'mismatch first receipts')
    for item in source:
        pid=item['id']
        p=planned[pid]
        case=f"{p['step']:03}-{p['slot']}"
        if case not in spec:continue
        check(all(spec[case][k]==p[k] for k in ('judge','task','snapshot')),'wrong assessment conditions')
        artifact=Path(item['source'])/'streams.py'
        original=item['artifacts']['streams.py']
        check(filehash(artifact)==original and item['artifacts']['patch.diff']==filehash(artifact.parent/'patch.diff'),
              'changed first submission')
        code=artifact.read_bytes().decode()
        alias=secrets.token_hex(10)
        save(SECRET/(alias+'.json'),{'case':case,'sha256':original,'streams.py':code})
        jobs.append(dict(id=pid,case=case,alias=alias,sha256=original,criterion=spec[case]['s1_extra_sha256'],
                         prospective=item['started_ms']>locked,status=item['judgment']['status']))
    random.Random(274200).shuffle(jobs)
    durable(SECRET/'tickets.jsonl',emit(jobs))
    return jobs


def main():
    jobs=pack()
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcome=list(pool.map(run_trial,jobs))
    merged=[dict(id=j['id'],alias=j['alias'],case=j['case'],prospective=j['prospective'],
                 source_status=j['status'],value=r['report']['s1'],ms=r['execution_ms'],proof=digest(r))
            for j,r in zip(jobs,outcome,strict=True)]
    buf=emit(merged)
    dest=ROOT/'s1.jsonl'
    if dest.exists():check(dest.read_bytes()==buf,'scores changed')
    else:durable(dest,buf)
    print('s1 receipts',len(merged),'prospective',sum(e['prospective'] for e in merged),'digest',sha(buf))


if __name__=='__main__':main()
