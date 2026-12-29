"""Сверка первого теста с полными числовыми свидетельствами без передачи закрытых заданий."""
from collections import Counter
import argparse
from pathlib import Path
import re
import sys

ROOT=Path.cwd().resolve()
if __name__=='__main__':sys.path.insert(0,str(ROOT/'analysis'))
from facts import check,data,digest,emit,filehash,load,rows,sha,uniq

RUNS=('hist02','hist05','fresh02')
OUTPUT='test-receipts.jsonl'
CONTROL=sha(data(dict(ok=True,output='F02:ok,ok,ok'))+b'\n')


def scalar(x):
    return type(x)is int and x>=0


def hashed(value):
    return type(value)is str and bool(re.fullmatch(r'[0-9a-f]{64}',value))


def lint_observation(v):
    if scalar(v)or v in ('invalid','unexpected-fix'):return True
    return isinstance(v,list) and all(type(pair)is list and len(pair)==2 and all(scalar(p)for p in pair)for pair in v)


def qualified(run,task,v):
    """Сначала проверить допустимость полей. Не передавать логи, свободные тексты или входные примеры."""
    short={'success','critical','status','reason'}
    if v['status']=='timeout':
        check(set(v)==short and v['success']==0 and v['reason']=='wall','unexpected timeout')
        return
    check(set(v)==short|{'elapsed_ms','assessed_ms','passed','evidence'} and v['status'] in ('judged','refused') and
          scalar(v['elapsed_ms'])and scalar(v['assessed_ms']) and v['passed']in (0,1) and
          v['success']==int(v['status']=='judged' and v['passed']==1),'non-receipt output')
    e=v['evidence']
    what=v['reason']
    if run=='fresh02':
        check(set(e)=={'attempts','checks','stable','receipt'} and hashed(e['receipt'])and
              e['attempts']in (0,3)and e['checks']==5 and type(e['stable'])is bool and
              what in ('pass','candidate_error','unstable','mismatch'),'fresh evidence')
        check(bool(v['passed'])==(what=='pass')==(e['receipt']==CONTROL),'wrong raw-vector hash')
    elif run=='hist02':
        check(what in ('pass','unstable','mismatch','candidate_error')and bool(v['passed'])==(what=='pass'),
              'unexpected SQL status')
        if task['slot']:
            check(set(e)=={'attempts','checks','stable','results'} and len(e['results'])==3 and
                  all(re.fullmatch(r'ok|missing|timeout|error|(?:behavior|mutation|parse)-[0-9]+',s)
                      for s in e['results']),'probe evidence')
            check((e['results']==['ok']*3)==bool(v['passed']),'trial contradiction')
        else:
            check(set(e)=={'attempts','checks','stable','passed'} and len(e['passed'])==3 and
                  all(scalar(n) and n<=e['checks'] for n in e['passed']),'check counts')
            check((e['passed']==[e['checks']]*3)==bool(v['passed']),'trial contradiction')
        check(e['attempts']==3 and scalar(e['checks']) and type(e['stable'])is bool,'missing SQL measurement')
    elif task['slot']:
        check(what in ('pass','diagnostics','candidate-error') and hashed(e['judge'])and
              bool(v['passed'])==(what=='pass'),'probe reason')
        if what=='candidate-error':
            check(set(e)=={'judge'},'unexpected error payload')
        else:
            check(set(e)=={'failed','observed','cases','judge','digest'} and hashed(e['digest'])and
                  scalar(e['cases']) and len(e['observed'])==e['cases'] and
                  all(lint_observation(p)for p in e['observed'])and
                  all(scalar(i)and i<e['cases']for i in e['failed'])and
                  (not e['failed'])==bool(v['passed']),'wrong positions')
    else:
        check(what in ('proposal_failed','accepted','behavior','incomplete') and
              bool(v['passed'])==(what=='accepted'),'suite reason')
        if what=='proposal_failed':
            check(e=={},'unexpected proposal failure detail')
        elif what=='incomplete':
            check(set(e)=={'complete','check_sha256'} and hashed(e['check_sha256'])and e['complete']is False,
                  'not incomplete')
        else:
            keys={'runs','vectors','contract_passed','failures'}
            check(set(e)==keys|{'complete','check_sha256'} and hashed(e['check_sha256'])and e['complete']is True and
                  all(scalar(e[k])for k in keys) and e['failures']<=e['runs'] and e['contract_passed']<=e['vectors']
                  and bool(v['passed'])==(not e['failures'] and e['contract_passed']==e['vectors']),'suite evidence')


def bind(record,task,item):
    rid=record['id']
    check(set(item)=={'first','assignment','judge','verdict'}and item['assignment']==rid and
          item['first']==record['response_sha256'] and item['judge']==task['judge'],'first receipt')
    v=item['verdict']
    target=record['judgment']
    check(digest(v)==target['judgment_sha256'] and digest(v['reason'])==target['reason_sha']and
          all(v.get(k)==target.get(k)for k in ('success','status','passed','critical')) and
          v['critical']in (0,1) and hashed(item['first']) and hashed(item['judge']),'changed verdict')
    qualified(record['run'],task,v)


def source(root,lab,run):
    table=root/'export'/run
    check((root/'journal'/f'{run}-closed.json').exists()and run in RUNS,'closed only')
    primary=rows(table/'primary.jsonl')
    plan=uniq(rows(root/'reg'/run/'plan.jsonl'))
    for r in primary:
        packet=lab/'raw'/run/'packets'/r['id'][:20]/'verdict.json'
        check(packet.resolve()==packet,'external verdict')
        item=load(packet)
        bind(r,plan[r['id']],item)
        yield item


def report(root,run):
    folder=root/'export'/run
    primary=rows(folder/'primary.jsonl')
    receipts=rows(folder/OUTPUT)
    plan=uniq(rows(root/'reg'/run/'plan.jsonl'))
    statuses=Counter()
    for r,v in zip(primary,receipts,strict=True):
        bind(r,plan[r['id']],v)
        statuses[v['verdict']['reason']]+=1
    n=len({v['assignment']for v in receipts})
    check(n==len(primary)==len({v['first']for v in receipts}),'duplicate first packet')
    same=sum(v['verdict'].get('evidence',{}).get('receipt')==CONTROL for v in receipts)
    return dict(bound=n,assigned_judges=len({v['judge']for v in receipts}),first_response_hashes=n,
                reasons=statuses,inner_fresh_success_hash=CONTROL if run=='fresh02'else None,
                matches_inner_hash=same,evidence=filehash(folder/OUTPUT))


def local(root,lab,run):
    check(emit(source(root,lab,run))==(root/'export'/run/OUTPUT).read_bytes(),'raw verdict drift')
    return len(rows(root/'export'/run/OUTPUT))


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('run',choices=RUNS)
    a.add_argument('--extract',action='store_true')
    cmd=a.parse_args()
    if cmd.extract:
        raw=emit(source(ROOT,ROOT,cmd.run))
        with (ROOT/'export'/cmd.run/OUTPUT).open('xb')as f:f.write(raw)
    print(report(ROOT,cmd.run))
