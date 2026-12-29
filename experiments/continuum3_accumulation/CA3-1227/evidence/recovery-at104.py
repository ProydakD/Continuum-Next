"""Воспроизведение инцидента по первичным хешам; ни записи в журнал, ни запуска моделей."""
from pathlib import Path
import difflib
from facts import check,data,digest,filehash,load,rows,receipt_increments,receipts,uniq

MEASURE='cb839fad5ceaf83b72fe8a63eca492c840825b8c8d876609e24f15e470e1a8b8'


def control(root):
    original='evidence/facts-at-gate.py'
    updated='analysis/facts.py'
    registered=load(root/'journal/w4-qualification.json')['frozen_files'][updated]
    check(filehash(root/original)==registered,'missing original accounting version')
    def split(k):return (root/k).read_bytes().decode().splitlines(keepends=True)
    change=''.join(difflib.unified_diff(split(original),split(updated),fromfile=original,tofile=updated))
    check(change.encode()==(root/'evidence/counter104.patch.txt').read_bytes(),'unregistered estimator change')
    proof=load(root/'evidence/counter104.json')
    before=load(root/'evidence/stop104.json')
    check(proof['id']==before['id'] and proof['run']==before['run']=='hist02','wrong incident')
    duplicate=next(t for t in proof['usage'] if t['seq']==84)
    check(all(duplicate[k]==v for k,v in before['bill'].items()),'notification changed')
    raw,known=receipts(proof)
    check(known and len(receipt_increments(proof))==30 and len(proof['usage'])==31,'missing notifications')
    # Также независимо проверить внутренние равенства по расположению каждой пары чисел.
    prior={}
    doubles=[]
    for bill in proof['usage']:
        delta={k:x-prior.get(k,0) for k,x in bill['total'].items()}
        if delta!=bill['last']:
            check(not any(delta.values()),'unexplained increment')
            doubles.append(bill['seq'])
        prior=bill['total']
    check(doubles==[84] and prior==proof['completion']['usage'],'terminal usage mismatch')
    return proof,before,raw


def report(root):
    proof,before,raw=control(root)
    folder=root/'export/hist02'
    prefix=rows(folder/'log.jsonl')
    count=before['events']
    check(prefix[count-1]['head']==before['head'] and prefix[count]['previous']==before['head'] and
          prefix[count]['id']==proof['id'] and
          [row['state'] for row in prefix[count:count+3]]==['sealed','judged','sealed'] and
          prefix[count+2]['head']==load(root/'journal/hist02-104.json')['head'],'recovery continuity')
    impacted=[t['id'] for t in rows(root/'reg/hist02/plan.jsonl') if t['wave']==104]
    check(len(impacted)==4 and impacted[2]==proof['id'],'unexpected assignment order')
    observed={s['id']:s for s in rows(folder/'primary.jsonl') if s['id'] in impacted}
    check(len(observed)==4,'missing response')
    artifacts=before['artifacts']
    for receipt in observed.values():
        sub=receipt['source']+'/'
        for name in ('trace.jsonl','changes.json','patch.diff','physical.manifest'):
            check(artifacts[sub+name]==receipt['artifacts'][name],'changed packet at recovery')
    row=observed[proof['id']]
    check(row['usage']==proof['usage'] and digest(row['metering'])==MEASURE and
          receipts(row)==(raw,True) and len(row['calls'])==29,'counter recovery error')
    return dict(id=proof['id'],wave=104,step=80,notifications=31,increments=30,raw_totals=raw,
                extra_notification=before['bill']['last'],incident_head=before['head'],
                sealed_head=prefix[count+2]['head'],added_events=3,reissued=0,
                responses_unchanged=4,unallocated=True,full_measures_sha256=MEASURE)


def local(root,lab):
    saved=lab/'work/recovery/hist02-wave104'
    previous=load(root/'evidence/stop104.json')
    for k,h in previous['artifacts'].items():
        name=Path(k).name
        source=saved/name if name in ('ledger.sqlite','sealed.jsonl','hist02-103.json') else lab/k
        check(source.resolve()==source and source.is_relative_to(lab) and filehash(source)==h,
              'changed stop record '+k)
    return len(previous['artifacts'])
