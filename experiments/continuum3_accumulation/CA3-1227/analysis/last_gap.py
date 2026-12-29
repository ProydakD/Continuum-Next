"""Архивная диагностика задержки ответа, без исполнения пользовательского кода и обращения к модели."""
import argparse
from collections import Counter
import math
from pathlib import Path
import statistics
import sys

if __name__ == '__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parent))
from facts import check,data,digest,load,parse,rows,sha,uniq
from receipt233 import ID

SERIES=('cal1','ref1','dev1','hist02','hist05','fresh02')
OUT='export/hist05/last-gap.json'
HANDS=('A','B','C','D','D10','D0')


def distribution(values):
    z=sorted(values)
    check(z and all(type(n) is int and n>=0 for n in z),'bad duration')
    return dict(n=len(z),min_ms=z[0],median_ms=statistics.median(z),
                p95_ms=z[math.ceil(0.95*len(z))-1],max_ms=z[-1])


def select(record, trace):
    last=next(c for c in reversed(record['calls']) if c['name']=='edit_file' and not c['error'])
    out=[]
    for n,item in enumerate(trace):
        if n<last['seq']:
            continue
        row=dict(seq=n,ms=item['ms'],event=item['event'],prior=item['previous'],stamp=digest(item))
        if item['event']=='engine_error':
            check(set(item['body'])=={'will_retry'} and type(item['body']['will_retry']) is bool,
                  'not the expected error record')
            row['will_retry']=item['body']['will_retry']
        out.append(row)
    return dict(id=record['id'],file=record['artifacts']['trace.jsonl'],timeline=out)


def scan(root,lab):
    by_run={}
    found=None
    for series in SERIES:
        totals=Counter()
        for row in rows(root/'export'/series/'primary.jsonl'):
            folder=lab/'raw'/series/'packets'/row['id'][:20]
            path=folder/'trace.jsonl'
            check(row['source']==folder.relative_to(lab).as_posix() and path.resolve()==path and
                  path.is_relative_to(lab), 'source')
            raw=path.read_bytes()
            check(sha(raw)==row['artifacts']['trace.jsonl'],'altered trace')
            previous=None
            events=[parse(line) for line in raw.splitlines()]
            for item in events:
                check(item['previous']==previous,'broken trace')
                previous=digest(item)
            check(previous==row['trace_head'],'different endpoint')
            notices=sum(e['event']=='engine_error' for e in events)
            check(notices==row['automated_retry_notices'],'wrong engine_error count')
            totals.update(traces=1,events=len(events),engine_errors=notices)
            if notices:
                check(found is None and series=='hist05' and row['id']==ID,'different exception')
                found=select(row,events)
        by_run[series]=dict(totals)
        print(series,by_run[series],flush=True)
    check(found is not None,'missing event')
    return dict(by_run=by_run,episode=found)


def paired(block):
    labels=[('D','D10'),('D','D0'),('D10','D0'),('D','A'),('D','B'),('D','C')]
    check(len(block) and all(set(x)==set(HANDS) and set(x.values())<={0,1} for x in block),
          'different outcome support')
    result={}
    for left,right in labels:
        a=sum(r[left] for r in block)
        b=sum(r[right] for r in block)
        result[left+'-'+right]=dict(left=a,right=b,n=len(block),pp=100*(a-b)/len(block))
    return result


def compare(block,index):
    check(0<=index<len(block) and len(block)>1, 'out of range')
    low=block[index]
    check(low['D0']==0,'not the observed timeout')
    upper=block[:index]+[dict(low,D0=1)]+block[index+1:]
    return dict(original=paired(block),without_position=paired(block[:index]+block[index+1:]),
                D_vs_empty_if_missing=[paired(upper)['D-D0']['pp'],paired(block)['D-D0']['pp']])


def chronology(record,episode):
    stream=episode['timeline']
    check(episode['id']==record['id']==ID and episode['file']==record['artifacts']['trace.jsonl']
          and stream[-1]['stamp']==record['trace_head'] and stream[-1]['event']=='complete','trace link')
    check([x['seq'] for x in stream]==list(range(30,42)) and
          [x['event'] for x in stream]==['request','response','usage']*3+['usage','engine_error','complete'],
          'different tail')
    for a,b in zip(stream,stream[1:]):
        check(a['stamp']==b['prior'] and a['ms']<=b['ms'],'unbound tail')
    by_seq={r['seq']:r for r in stream}
    for v in record['usage'][-4:]:
        item=by_seq[v['seq']]
        check(item['ms']==v['ms'] and item['event']=='usage' and
              item['stamp']==digest(dict(ms=v['ms'],event='usage',previous=item['prior'],
                                         body=dict(last=v['last'],total=v['total']))),'changed usage event')
    trigger=by_seq[40]
    check(trigger['will_retry'] is True and trigger['stamp']==digest(dict(ms=trigger['ms'],
            event='engine_error',previous=trigger['prior'],body=dict(will_retry=True))), 'error receipt')
    edit,*tests=record['calls'][-3:]
    check(record['proposal_bytes']>0 and edit['name']=='edit_file' and not edit['error']
          and all(t['name']=='run_checks' and not t['error'] and t.get('failed')==0 for t in tests),
          'visible checks')
    for call in (edit,*tests):
        check(by_seq[call['seq']]['ms']==call['ms'] and
              by_seq[call['done']]['ms']==call['ms']+call['elapsed'],'call timing')
    timing=record['timing']
    start=timing['thread_start']
    return dict(id=ID,edit_done_ms=by_seq[edit['done']]['ms']-start,checks=[t['index'] for t in tests],
                last_visible_ms=by_seq[tests[-1]['done']]['ms']-start,notice_ms=trigger['ms']-start,
                retry_flag=trigger['will_retry'],remaining_ms=timing['model_end']-trigger['ms'],
                no_operations_after=True,complete_ms=stream[-1]['ms']-start,
                model_end_ms=timing['model_end']-start,observation_origin='thread_start')


def report(root):
    control=load(root/OUT)
    for series in SERIES:
        source=rows(root/'export'/series/'primary.jsonl')
        block=control['by_run'][series]
        check(block['traces']==len(source) and block['engine_errors']==int(series=='hist05')
              ==sum(r['automated_retry_notices'] for r in source),'inventory mismatch')
        if series=='hist05':
            by_id=uniq(source)
    slots=rows(root/'reg/hist05/plan.jsonl')
    probes=[r for r in slots if r['role']=='probe']
    p=next(x for x in probes if x['id']==ID)
    r=by_id[ID]
    check(len(probes)==240 and (p['step'],p['slot'],p['arm'])==(200,1,'D0')
          and r['judgment']['status']=='timeout' and r['automated_retry_notices']==1,
          'not the same contrast')
    position={(x['step'],x['slot'],x['arm']):by_id[x['id']] for x in probes}
    check(len(position)==240,'repeated probe cell')
    def gap(item):
        return item['timing']['model_end']-item['usage'][-1]['ms']
    others=distribution([gap(v) for v in position.values() if v['id']!=ID])
    block=[{a:position[200,k,a]['judgment']['success'] for a in HANDS} for k in range(1,9)]
    return dict(scope='post_hoc_automatic_only',notices=control['by_run'],episode=chronology(r,control['episode']),
                after_last_usage_ms=gap(r),other_probes=others,
                same_task_ms={a:gap(position[200,1,a]) for a in HANDS},effects=compare(block,0))


def local(root,lab):
    source=scan(root,lab)
    check((root/OUT).read_bytes()==data(source)+b'\n','different trace sample')
    return sum(x['traces'] for x in source['by_run'].values())


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--extract-once',action='store_true')
    opt=parser.parse_args()
    base=Path.cwd()
    if opt.extract_once:
        check(not (base/OUT).exists() and (base/'journal/last-gap-plan.json').is_file(), 'new destination')
        projection=scan(base,base)
        with (base/OUT).open('xb') as f:
            f.write(data(projection)+b'\n')
    print(report(base))
