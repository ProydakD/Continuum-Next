"""Ограниченная поправка счётчика для hist05. Исходная проверка не правится.

На время одного синхронного процесса подменяется только перечислитель приращений.
Для всех иных ID используется тот же самый строгий расчёт. Число уведомлений,
журнал, цена, статусы и правила разметки не меняются. Точная стоимость неизвестна.
"""
from contextlib import contextmanager
from pathlib import Path
import runpy
import sys
import threading

if __name__ == '__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parent))
import facts
from facts import check, digest, filehash, load, rows

ID = '144a5f3a39a018350f9b2b900a739c55eca32140f024d8e264bb53e0c03dbb6a'
TRACE = '1702e1ab0dad71678bd254a56c9632f4ba6c2117e25d780b7bdf49527dd9dcba'
USAGE = '34f413a9214d3ca3366ba27d97fd93b3fcabe3121367820f5cd6e9ae98922054'
MEASURE = '5c14df773ffa9b7b0f163c0f7f5170fb81c8f2eefc4e72986ac3f077f92a19c2'
STOP = '858de77b9476801a949009f79072d381654cb2a19cd19e3a40c526a9bb4df658'
FACTS = '9c7ebf2835dd48912b3fbed5ba048eb67899a5960c47e469cc63d53469795ab4'
ORIGINAL = facts.receipt_increments


def increments(record):
    if record.get('id') != ID:
        return ORIGINAL(record)
    series = record['usage']
    check(record['run']=='hist05' and record['artifacts']['trace.jsonl']==TRACE and
          len(series)==13 and digest(series)==USAGE and digest(record['metering'])==MEASURE,
          'not the exact affected record')
    left,right=series[-2:]
    check((left['seq'],right['seq'])==(38,39) and right['ms']-left['ms']==702 and
          left['last']==right['last'] and left['total']==right['total'] and
          record['completion']['usage'] is None and
          record['completion']['usage_lower_bound']==right['total']==record['metering']['incomplete_usage_lower_bound'],
          'different lower bound')
    return series[:-1]


@contextmanager
def accounting(root):
    check(filehash(root/'analysis/facts.py')==FACTS and filehash(facts.__file__)==FACTS and
          filehash(root/'evidence/stop233.json')==STOP,'changed source of recovery')
    check(threading.current_thread() is threading.main_thread() and
          facts.receipt_increments is ORIGINAL,'single synchronous projection only')
    facts.receipt_increments=increments
    try:
        yield
    finally:
        facts.receipt_increments=ORIGINAL


def control(root):
    before=load(root/'evidence/stop233.json')
    proof=load(root/'evidence/counter233.json')
    check((before['run'],before['wave'],before['step'],before['slot'])==('hist05',233,200,1)
          and before['id']==proof['id']==ID and before['events_duplicated']==[38,39],
          'different stop')
    check(before['artifacts']['raw/hist05/packets/'+ID[:20]+'/trace.jsonl']==TRACE
          and len(before['artifacts'])==39,'different stop files')
    check(proof['usage'][-1]['last']==before['bill']['last'] and
          proof['usage'][-1]['total']==before['bill']['total'],'different receipt')
    try:
        facts.receipts(proof)
    except ValueError as exc:
        check('counter drift:' in str(exc),'different original failure')
    else:
        raise ValueError('missing failure')
    with accounting(root):
        raw,complete=facts.receipts(proof)
    check(not complete and facts.receipt_increments is ORIGINAL and len(increments(proof))==12,
          'different status')
    prior={k:0 for k in before['bill']['last']}
    repeats=[]
    for bill in proof['usage']:
        add={k:bill['total'][k]-v for k,v in prior.items()}
        if add!=bill['last']:
            check(not any(add.values()),'drift in another event')
            repeats.append(bill['seq'])
        prior=bill['total']
    check(repeats==[39] and prior==proof['completion']['usage_lower_bound'], 'terminal drift')
    return before,proof,raw


def report(root):
    before,proof,raw=control(root)
    group=[p['id'] for p in rows(root/'reg/hist05/plan.jsonl') if p['wave']==233]
    check(len(group)==6 and group[3]==ID,'different ending block')
    log=rows(root/'export/hist05/log.jsonl')
    count=before['events']
    states=[(ID,'sealed')]+[(rid,s) for rid in group[4:] for s in ('judged','sealed')]
    check(log[count-1]['head']==before['head']==log[count]['previous'] and
          [(r['id'],r['state']) for r in log[count:count+5]]==states and
          log[count+4]['head']==load(root/'journal/hist05-233.json')['head'],'wrong ledger continuation')
    observed={r['id']:r for r in rows(root/'export/hist05/primary.jsonl') if r['id'] in group}
    check(len(observed)==6,'incomplete group')
    for r in observed.values():
        for name in ('trace.jsonl','changes.json','patch.diff','physical.manifest'):
            check(before['artifacts'][r['source']+'/'+name]==r['artifacts'][name],'changed packet')
    actual=observed[ID]
    with accounting(root):
        check(actual['usage']==proof['usage'] and facts.receipts(actual)==(raw,False) and
              not facts.costs_by_operation(actual,False)[0] and actual['metering']['shadow_deci_microusd'] is None,
              'different status after recovery')
    return dict(id=ID,wave=233,step=200,slot=1,notifications=13,increments=12,
                lower_bound=raw,total_known=False,extra_notification=before['bill']['last'],
                unallocated=True,full_measures_sha256=MEASURE,incident_head=before['head'],
                sealed_head=log[count+4]['head'],added_events=5,reissued=0,responses_unchanged=6)


def local(root,lab):
    saved=lab/'work/recovery/hist05-wave233'
    before=load(root/'evidence/stop233.json')
    for k,h in before['artifacts'].items():
        name=Path(k).name
        p=saved/name if name in ('ledger.sqlite','sealed.jsonl','hist05-232.json') else lab/k
        check(p.resolve()==p and p.is_relative_to(lab) and filehash(p)==h,'changed stop file '+k)
    prefix=(saved/'sealed.jsonl').read_bytes()
    check(len(prefix.splitlines())==1032 and (lab/'raw/hist05/sealed.jsonl').read_bytes().startswith(prefix),
          'different promoted prefix')
    return len(before['artifacts'])


def main():
    root=Path.cwd()
    mode,*args=sys.argv[1:]
    if mode=='control':
        print('confirmed lower bound',control(root)[2])
        return
    check((root/'journal/hist05-closed.json').is_file(), 'unclosed history')
    if mode=='verify':
        print(report(root))
        return
    if mode=='audit_diff':
        check(args in (['lock','eslpanel','hist05'],['verify','eslpanel','audit_esl'],
                       ['join','eslpanel','audit_esl']), 'not this audit')
    else:
        check(mode in {'lineage','similarity','operations_log','basis','stats'} and args
              and args[0]=='hist05' and (not args[1:] or args[1:] in (['--compare'],['--extract'])),
              'unknown accounting command')
    runner=root/'analysis'/(mode+'.py')
    sys.argv=[str(runner),*args]
    with accounting(root):
        runpy.run_path(str(runner),run_name='__main__')


if __name__=='__main__':main()
