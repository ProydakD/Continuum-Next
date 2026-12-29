"""Чувствительность к расхождению двух полных автоматических приёмок SQLFluff."""
import argparse
from collections import Counter
import concurrent.futures
from pathlib import Path
import re
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':sys.path.insert(0,str(ROOT/'analysis'))
from facts import check,data,digest,emit,filehash,load,rows,sha,uniq

ARMS=('A','B','C','D','D0','D10')
CONTROLS=('reference','alternate')
FOLDER='export/hist02'
OUTPUT='repeat-followup.jsonl'
READINGS=(1,3,3,1)
COUNTS=(50,200)


def matrices(first,second):
    """Двоичные пределы при изменении только клеток, различающихся между чтениями."""
    check(set(first)==set(second)=={(k,q,a) for k in COUNTS for q in range(1,9) for a in ARMS},'probe geometry')
    check(all(type(x)is int and x in (0,1) for t in (first,second) for x in t.values()),'nonbinary')
    result={}
    for k in COUNTS:
        common=[q for q in range(1,9) if all(first[k,q,a]==second[k,q,a] for a in ARMS)]
        for label,base in [('H','D10'),('M','D0')]:
            def contrast(t,slots):
                if not slots:return None
                return 100*sum(t[k,q,'D']-t[k,q,base] for q in slots)/len(slots)
            def extent(low,high):
                return 100*sum(low(first[k,q,'D'],second[k,q,'D'])-high(first[k,q,base],
                               second[k,q,base]) for q in range(1,9))/8
            result[label+str(k)]=dict(original=contrast(first,range(1,9)),repeat=contrast(second,range(1,9)),
                                     common=contrast(first,common),slots=common,lo=extent(min,max),hi=extent(max,min))
    left,right=result['H50'],result['H200']
    delta={k:right[k]-left[k] if right[k] is not None and left[k] is not None else None
           for k in ('original','repeat','common')}
    result['G']=dict(delta,lo=right['lo']-left['hi'],hi=right['hi']-left['lo'])
    return result


def selection(base):
    from offline_repeat import report
    folder=base/FOLDER
    current=report(base,'hist02')
    contrasts=current['differences']
    plan=uniq(rows(base/'reg/hist02/plan.jsonl'))
    orig=uniq(rows(folder/'primary.jsonl'))
    replay=uniq(rows(folder/'repeat.jsonl'))
    check(set(plan)==set(orig)==set(replay) and len(plan)==1080,'not full')
    keys=sorted({(plan[c['id']]['step'],plan[c['id']]['slot']) for c in contrasts})
    check(keys==[(50,4),(50,6)] and len(contrasts)==5 and
          all(c['previous']['reason_sha']==digest('pass') and c['repeated']['reason_sha']==digest('unstable')
              for c in contrasts),'unexpected contrasts')
    first={}
    repeat={}
    sources={}
    for rid,row in plan.items():
        step,q,a=row['step'],row['slot'],row['arm']
        if q and step in COUNTS:
            first[step,q,a]=orig[rid]['judgment']['success']
            repeat[step,q,a]=replay[rid]['verdict']['success']
        if (step,q) not in keys:continue
        check(orig[rid]['completion']['status']=='completed','no finished patch')
        sources[step,q,a]=dict(id=rid,patch=orig[rid]['artifacts']['patch.diff'],
                               response=orig[rid]['response_sha256'],judge=row['judge'],task=row['task'],
                               replay=replay[rid]['digest'],changed=not replay[rid]['same'])
    controls={(x['step'],x['slot']):x for x in rows(base/'evidence/probe-scope-p02-one/scope.jsonl')}
    for k,q in keys:
        for record in controls[k,q]['scope']:
            a=record['label']
            check(a in CONTROLS and record['scope_ok'],'reference')
            sources[k,q,a]=dict(source=controls[k,q]['key'],edit=record['command'],judge=sources[k,q,'A']['judge'])
    check(len(sources)==16,'bound trials')
    return sources,matrices(first,repeat)


def queue(sources):
    for period,workers in enumerate(READINGS,1):
        ordered=sorted(sources,key=lambda pos:digest([274200,period,*pos]))
        for ix,(k,q,arm) in enumerate(ordered,1):
            yield dict(period=period,workers=workers,position=ix,step=k,slot=q,arm=arm,source=sources[k,q,arm])


def summarize(results):
    def group(items):
        internal=[code for r in items for code in r['results']]
        return dict(total=len(items),accepted=sum(r['success']for r in items),internal=Counter(internal),
                    no_results=sum(not r['results']for r in items),reason=Counter(r['reason'] for r in items),
                    process_ms=sum(r['elapsed_ms'] for r in items))
    return {str(n):{k:group([r for r in results if r['case']['workers']==n and
            ((r['case']['arm']in CONTROLS)==(k=='control'))])for k in ('control','submission')}for n in (1,3)}


def verify(v,case):
    check(v['case']==case and v['digest']==digest({k:x for k,x in v.items()if k!='digest'}),'binding')
    check(type(v['elapsed_ms'])is int and v['elapsed_ms']>=0 and type(v['started_ms'])is int,'clock')
    status=v['results']
    check(type(status)is list and len(status)in (0,3) and all(re.fullmatch(
          r'ok|missing|timeout|error|(?:behavior|mutation|parse)-[0-9]+',s)for s in status),'diagnostic code')
    expected=('candidate_error' if not status else 'unstable' if len(set(status))>1 else
              'pass' if status==['ok']*3 and v['success']==1 else 'mismatch')
    check(v['reason']==expected and v['success']==int(expected=='pass'),'misclassified')


def report(base):
    sources,impact=selection(base)
    trials=rows(base/FOLDER/OUTPUT)
    for v,case in zip(trials,queue(sources),strict=True):verify(v,case)
    for j in range(1,4):
        check(max(r['started_ms']+r['elapsed_ms']for r in trials if r['case']['period']==j)<=
              min(r['started_ms']for r in trials if r['case']['period']==j+1)+5,'mixed periods')
    return dict(sensitivity=impact,followup=summarize(trials),rechecks=len(trials),source=digest(list(queue(sources))),
                original_fixed=True,diagnostic=True,indeterminate_cause=True)


def bind(base,sources):
    sys.path.insert(0,str(base/'reg/hist02/engine'))
    from dispatch import assess
    from plan import reopen,read_card,provider
    _,schedule=reopen('hist02')
    import witness
    plan=uniq(schedule)
    loading={}
    inputs={}
    for pos,src in sources.items():
        step,q,a=pos
        if pos[:2] not in loading:loading[pos[:2]]=read_card(step,q)
        card=loading[pos[:2]]
        meta,files,report,entry=card
        check(meta['judge']==src['judge'],'judge changed')
        if a in CONTROLS:
            key=entry['key']
            check(src['source']==key,'different author control')
            probes=provider(entry)
            record=probes._lookup(key)
            spec=probes.fetch(probes.PRIVATE/'authored',record['authored'])
            patch={probes.TARGET:files[probes.TARGET]+spec['solutions'][a].encode()}
            trial=witness.example(probes,dict(key=key,base_prompt=meta['task']),patch,report)
            check(trial['scope_ok'] and trial['command']==src['edit'],'wrong author control')
            inputs[pos]=(probes.judge,(key,patch))
        else:
            rid=src['id']
            row=plan[rid]
            path=base/'raw/hist02/packets'/rid[:20]
            check(path==path.resolve()and (row['step'],row['slot'],row['arm'])==pos,'first assignment')
            response=load(path/'response.json')
            check(digest(response)==src['response'] and response['assignment']==rid and
                  filehash(path/'patch.diff')==src['patch'] and row['task']==meta['task'],'first patch')
            inputs[pos]=(assess,(base/'raw/hist02',row,'historical',dict(response=response),card))
    return inputs


def execute(base,live):
    sources,impact=selection(base)
    work=list(queue(sources))
    print('original, repeat, matched and bounds',impact)
    inputs=bind(base,sources)
    print('inputs',len(inputs),'queue',len(work),digest(work),flush=True)
    if not live:return
    gate=load(base/'journal/repeat-followup-plan.json')
    for f,h in gate['frozen_files'].items():
        check(filehash(base/f)==h,'changed input '+f)
    output=base/FOLDER/OUTPUT
    check(not output.exists(),'already done')
    folder=base/'work/repeat-followup'
    folder.mkdir(exist_ok=True)
    from common import durable
    def trial(case):
        dest=folder/(digest(case)+'.json')
        if dest.exists():
            row=load(dest)
        else:
            fn,args=inputs[case['step'],case['slot'],case['arm']]
            stamp=time.time_ns()//1000000
            start=time.monotonic_ns()
            event=fn(*args)
            row=dict(case=case,started_ms=stamp,elapsed_ms=(time.monotonic_ns()-start)//1000000,
                     results=event['evidence'].get('results',[]),success=event['success'],reason=event['reason'])
            row['digest']=digest(row)
            durable(dest,data(row)+b'\n')
        verify(row,case)
        return row
    obtained=[]
    for i,workers in enumerate(READINGS,1):
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            obtained+=list(pool.map(trial,[r for r in work if r['period']==i]))
        print('pass',i,len(obtained),flush=True)
    durable(output,emit(obtained))
    print(report(base)['followup'])


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('--execute-local',action='store_true')
    a.add_argument('--verify',action='store_true')
    args=a.parse_args()
    if args.verify:print(report(ROOT))
    else:execute(ROOT,args.execute_local)
