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
    change=''.join(difflib.unified_diff(split(original),split('evidence/facts-at104.py'),fromfile=original,tofile=updated))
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


def control_165(root):
    # Привязка новой редакции к точной предыдущей, в том числе к коду этой проверки.
    changes=[]
    for script in ('facts','recovery'):
        original=f'evidence/{script}-at104.py'
        updated=f'analysis/{script}.py'
        old=load(root/'journal/counter104-projection.json')['frozen_files'][updated]
        check(filehash(root/original)==old,'changed frozen version of '+script)
        def lines(name):return (root/name).read_bytes().decode().splitlines(keepends=True)
        changes.extend(difflib.unified_diff(lines(original),lines(updated),fromfile=original,tofile=updated))
    check(''.join(changes).encode()==(root/'evidence/counter165.patch.txt').read_bytes(),
          'unexpected change in accounting at 165')
    proof=load(root/'evidence/counter165.json')
    before=load(root/'evidence/stop165.json')
    check((proof['id'],proof['run'])==(before['id'],'hist02') and before['wave']==165 and
          before['anchor']==load(root/'journal/hist02-164.json')['head'],'wrong incident')
    raw,known=receipts(proof)
    check(known and len(receipt_increments(proof))==31 and len(proof['usage'])==32,'missing notifications')
    previous={}
    repeats=[]
    for bill in proof['usage']:
        delta={k:x-previous.get(k,0) for k,x in bill['total'].items()}
        if delta!=bill['last']:
            check(not any(delta.values()) and all(bill[k]==v for k,v in before['bill'].items()),
                  'unexplained increment')
            repeats.append(bill['seq'])
        previous=bill['total']
    check(repeats==[51] and previous==proof['completion']['usage'],'terminal usage mismatch')
    return proof,before,raw


def report_165(root):
    proof,before,raw=control_165(root)
    folder=root/'export/hist02'
    prefix=rows(folder/'log.jsonl')
    count=before['events']
    group=[r['id'] for r in rows(root/'reg/hist02/plan.jsonl') if r['wave']==165]
    check(len(group)==4 and group[0]==proof['id'],'unexpected assignment order')
    extra=[(group[0],'sealed')]+[(rid,s) for rid in group[1:] for s in ('judged','sealed')]
    check(prefix[count-1]['head']==before['head']==prefix[count]['previous'] and
          [(r['id'],r['state']) for r in prefix[count:count+7]]==extra and
          prefix[count+6]['head']==load(root/'journal/hist02-165.json')['head'],'recovery continuity')
    observed={s['id']:s for s in rows(folder/'primary.jsonl') if s['id'] in group}
    check(len(observed)==4,'missing response')
    for receipt in observed.values():
        sub=receipt['source']+'/'
        for name in ('trace.jsonl','changes.json','patch.diff','physical.manifest'):
            check(before['artifacts'][sub+name]==receipt['artifacts'][name],'changed packet at recovery')
    row=observed[proof['id']]
    measure='d01cabbf9b2bd4d74f20907bb4739dfa697d6d7e9dec4312db934af96500dcdd'
    check(row['usage']==proof['usage'] and digest(row['metering'])==measure and
          receipts(row)==(raw,True) and len(row['calls'])==30,'counter recovery error')
    return dict(id=proof['id'],wave=165,step=133,notifications=32,increments=31,raw_totals=raw,
                extra_notification=before['bill']['last'],incident_head=before['head'],
                sealed_head=prefix[count+6]['head'],added_events=7,reissued=0,
                responses_unchanged=4,unallocated=True,full_measures_sha256=measure)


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
    total=0
    for wave in (104,165):
        saved=lab/f'work/recovery/hist02-wave{wave}'
        previous=load(root/f'evidence/stop{wave}.json')
        for k,h in previous['artifacts'].items():
            name=Path(k).name
            source=saved/name if name in ('ledger.sqlite','sealed.jsonl',f'hist02-{wave-1:03d}.json') else lab/k
            check(source.resolve()==source and source.is_relative_to(lab) and filehash(source)==h,
                  'changed stop record '+k)
            total+=1
    return total
