"""Технический опыт на известных файлах. Оценивание читает только публичные проекции."""
from __future__ import annotations

import argparse
from collections import Counter
import datetime as dt
from importlib.metadata import version
from pathlib import Path
import re
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':sys.path.insert(0,str(ROOT/'analysis'))
from facts import K,check,data,digest,emit,filehash,load,rows,sha,uniq
from retention import ledger

CONDITION='projection bytes'
CELLS=('ordinary','complete','ordinary_watch','complete_watch')
SLOTS=53
HEX=re.compile('[0-9a-f]{64}')


def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def since(start):
    return (time.perf_counter_ns()-start)//1000


def source(slot):
    return f'tracked{slot:03}.dat'


def watch_spec():
    return data(dict(workspace='lab',sources=[dict(kind='file',source=source(n),path=source(n),
                       conditions=CONDITION) for n in range(1,SLOTS+1)]))


def frames(root):
    cards,maps,refs=ledger(root,'hist02')
    index={(c['step'],c['slot']):c for c in cards}
    assigned={}
    for step in range(1,201):
        key=(step+1,0) if step<200 else (200,1)
        state=maps[key]
        targets=sorted(index[step,0]['source_files'])
        check(1<=len(targets)<=5,'source count')
        for path in targets:
            p=digest(path)
            if p not in assigned:assigned[p]=len(assigned)+1
        check(len(assigned)<=SLOTS,'slot capacity')
        slots=[assigned[digest(p)] for p in targets]
        current={slot:state[path] for path,slot in assigned.items() if path in state}
        check(set(slots)<=current.keys(),'target missing after transition')
        yield dict(step=step,version=index[key]['snapshot'],assigned=len(assigned),
                   sources=[dict(slot=n,sha256=current[n]) for n in slots],
                   state=digest(sorted(current.items()))),current
    check(len(assigned)==SLOTS,'unexpected slot count')


def prompt(n,h):
    return source(n)+' SHA-256 '+h


def submitted(frame):
    claims=[]
    entries=[]
    for i,rec in enumerate(frame['sources'],1):
        claim='c'+str(i)
        claims.append(claim)
        name=source(rec['slot'])
        entries.extend([dict(kind='claim',id=claim,text=prompt(rec['slot'],rec['sha256'])),
             dict(kind='evidence',id='e'+str(i),claim=claim,stance='supports',source=name,
                  conditions=CONDITION,sha256=rec['sha256'],project_version=frame['version'],
                  text='Measured file bytes')])
    return claims,entries


def persist(store,frame,complete):
    from continuum_next import ConflictError
    start=time.perf_counter_ns()
    v=frame['version']
    claims,entries=submitted(frame)
    item=store.create_task(f"Input {frame['step']}",'Record file digests','Measure',
                           version=v,complete_basis=complete)
    tid=item['id']
    taken=store.claim_task(tid,expected_revision=1)
    checkpoint=store.checkpoint_task(tid,'Finish','Measured',expected_revision=2,
                                      release=False,entries=entries)
    prepared=since(start)
    start=time.perf_counter_ns()
    reasons=[]
    try:
        done=store.finish_task(tid,'Recorded',expected_revision=3,conclusions=claims,
                               version=v,conditions=CONDITION)
        outcome='finished'
    except ConflictError as exc:
        msg=str(exc)
        outcome='conflict'
        if msg.startswith('unusable conclusion '):
            reasons=msg.rsplit(': ',1)[-1].split(', ')
            check(all(re.fullmatch('[a-z_]{1,60}',r) for r in reasons),'unexpected reason')
        else:reasons=['unmapped_conflict']
        done=store.checkpoint_task(tid,'Recheck','Not finished',expected_revision=3,release=True)
    return tid,dict(key=digest(tid),revisions=[r['revision'] for r in (item,taken,checkpoint,done)],
               outcome=outcome,task_status=done['status'],reasons=reasons,entries=digest(entries),
               write_us=prepared,finish_us=since(start))


def retrieve(store,frame,tid,version):
    start=time.perf_counter_ns()
    packet=store.context(task_id=tid,for_use=True,limit=1,version=version,conditions=CONDITION)
    duration=since(start)
    found,=packet['matches']
    check(found['task_id']==packet['focus']==tid,'wrong task returned')
    claims=uniq(found['claims'])
    check(claims.keys()==set(submitted(frame)[0]),'missing claim in context')
    observed=[]
    for i,rec in enumerate(frame['sources'],1):
        c=claims[f'c{i}']
        check('text' not in c or c['text']==prompt(rec['slot'],rec['sha256']),'text drift')
        observed.append(dict(slot=rec['slot'],action=c['action'],visible='text' in c,
                    reasons=c['reasons'],complete=c.get('complete_basis',False),
                    accepted=c['accepted_at_close'],usable=c['usable']))
    return dict(from_step=frame['step'],key=digest(tid),read_us=duration,bytes=len(data(packet)),
                digest=digest(packet),observed=observed)


def put(folder,current,before,frame,watched,read):
    # При неизменных байтах не перезаписываем файл ради времени модификации.
    changed=[n for n,h in current.items() if h!=before.get(n)] if watched else []
    removed=sorted(before.keys()-current.keys()) if watched else []
    for n in removed:
        path=folder/source(n)
        check(path.parent==folder and path.is_file() and not path.is_symlink(),'unexpected slot')
        path.unlink()
    written=0
    for n in changed:
        raw=read(current[n])
        written+=(folder/source(n)).write_bytes(raw)
    for rec in frame['sources']:
        contents=(folder/source(rec['slot'])).read_bytes() if watched else read(rec['sha256'])
        check(sha(contents)==rec['sha256'],'input proof differs')
    return dict(materialized=len(changed),removed=len(removed),written=written)


def execute_cell(folder,path,sequence,kept,cell):
    from continuum_next import Store
    from p02_io import read
    spec=None
    start=time.perf_counter_ns()
    watched=cell.endswith('_watch')
    complete=cell.startswith('complete')
    if watched:
        spec=folder/'watch.json'
        spec.write_bytes(watch_spec())
    duration=since(start)
    db=folder/'memory.sqlite'
    previous={}
    tasks=[]
    with path.open('xb') as f:
        for frame,current in sequence:
            step=frame['step']
            t=time.perf_counter_ns()
            changes=put(folder,current,previous,frame,watched,read)
            prep_us=since(t)
            t=time.perf_counter_ns()
            store=Store(db,actor='tech',watch=spec)
            open_us=since(t)
            tid,record=persist(store,frame,complete)
            tasks.append((frame,tid))
            queries=[retrieve(store,prior,key,frame['version']) for prior,key in tasks] if step in kept else []
            tick=dict(cell=cell,frame=frame,open_us=open_us,setup_us=duration if step==1 else 0,
                material_us=prep_us,store_bytes=sum(p.stat().st_size for p in folder.glob('memory.sqlite*')),
                config_sha256=filehash(spec) if spec else None,queries=queries,**changes,**record)
            f.write(data(tick)+b'\n')
            if step in kept:
                f.flush()
                print(cell,step,len(queries),tick['outcome'],flush=True)
            previous=current


def execute(root,tag,smoke):
    check(re.fullmatch(r'[a-z][a-z0-9-]{0,20}',tag),'new trial name required')
    d=version('continuum-next')
    check(d==load(root/'reg/versions.json')['d']['packages']['continuum-next']=='2.7.4','product version')
    check(Path(sys.prefix).resolve()==(root/'work/denv').resolve(),'only isolated lab venv')
    sys.path.insert(0,str(root/'roles/bridge_p02'))
    start=utc()
    sequence=list(frames(root))
    kept=(3,) if smoke else K
    out=root/'export/factorial'/tag
    out.mkdir(parents=True,exist_ok=False)
    for case in CELLS:
        with tempfile.TemporaryDirectory(dir=root/'work',prefix='basis-') as tmp:
            execute_cell(Path(tmp),out/(case+'.jsonl'),sequence[:kept[-1]],kept,case)
    meta=dict(start=start,end=utc(),product=d,probe='direct-api',snapshots=list(kept),
              source=filehash(root/'export/hist02/source-revisions.jsonl'),scope='smoke' if smoke else 'technical',
              implementation=filehash(Path(__file__)),
              files={c:filehash(out/(c+'.jsonl')) for c in CELLS})
    with (out/'run.json').open('xb') as p:p.write(data(meta)+b'\n')
    return summarize(root,tag)


def checked(x):
    check(type(x) is int and x>=0,'non-integer counter')
    return x


def classify(prior,current,claims,closed,complete):
    metrics=Counter(records=1)
    check(len(prior['sources'])==len(claims),'claim cardinality')
    for rec,claim in zip(prior['sources'],claims,strict=True):
        check(claim['slot']==rec['slot'] and claim['accepted'] is closed and claim['complete'] is complete,
              'claim or closure mismatch')
        action=claim['action']
        check(action in ('use','recheck','exclude') and claim['usable'] is (action=='use') and
              type(claim['visible']) is bool and type(claim['reasons']) is list,'action')
        slot=rec['slot']
        same=current.get(slot)==rec['sha256']
        live=claim['visible'] and claim['usable']
        metrics.update(files=1,available_files=int(live),identical_files=int(same),
                       stale_text=int(not same and claim['visible']),
                       identical_not_available=int(same and not live),
                       missing_files=int(slot not in current),action_text_disagreement=int(claim['visible']!=claim['usable']))
        metrics[action]+=1
        for reason in claim['reasons']:metrics['reason:'+reason]+=1
    identical=metrics['files']==metrics['identical_files']
    available=metrics['files']==metrics['available_files']
    metrics.update(identical=int(identical),available=int(available),subset=int(0<metrics['available_files']<metrics['files']),
          hidden=int(metrics['available_files']==0),matching_available=int(identical and available),
          changed_available=int(not identical and available),matching_unavailable=int(identical and not available))
    return metrics


def cell_totals(series,sequence,kept,cell):
    keys=set()
    out=[]
    counters=Counter()
    before={}
    watched=cell.endswith('_watch')
    complete=cell.startswith('complete')
    for record,(frame,current) in zip(series,sequence,strict=True):
        t=frame['step']
        check(record['frame']==frame and record['cell']==cell and HEX.fullmatch(record['key']) and
              record['key'] not in keys and record['revisions']==[1,2,3,4] and
              record['entries']==digest(submitted(frame)[1]),'store input or identity')
        keys.add(record['key'])
        expected=sum(h!=before.get(n) for n,h in current.items()) if watched else 0
        check(record['materialized']==expected and record['removed']==(len(before.keys()-current.keys()) if watched else 0)
              and (record['written']>0)==(expected>0),'filesystem deltas')
        check(record['config_sha256']==(sha(watch_spec()) if watched else None) and
              (record['setup_us']==0 or t==1),'watch specification')
        check(record['outcome'] in ('conflict','finished') and (record['outcome']=='finished')==
              (record['task_status']=='done')==(not record['reasons']),'terminal outcome')
        counters[record['outcome']]+=1
        for reason in record['reasons']:counters['conflict:'+reason]+=1
        for name in ('setup_us','open_us','material_us','write_us','finish_us','written','materialized','removed'):
            counters[name]+=checked(record[name])
        queries=record['queries']
        check(len(queries)==(t if t in kept else 0),'snapshot interrogation count')
        before=current
        if not queries:continue
        buckets={'all':Counter(),'old':Counter(),'recent':Counter()}
        for i,q in enumerate(queries):
            prev=series[i]
            check(q['key']==prev['key'] and q['from_step']==i+1 and HEX.fullmatch(q['digest']),'wrong address')
            record_counts=classify(prev['frame'],current,q['observed'],prev['outcome']=='finished',complete)
            record_counts.update(read_us=checked(q['read_us']),bytes=checked(q['bytes']))
            buckets['all'].update(record_counts)
            buckets['old' if t-i>10 else 'recent'].update(record_counts)
        check(buckets['old']['records']==max(0,t-10) and buckets['recent']['records']==min(10,t),'age strata')
        counters['total_read_us']+=buckets['all']['read_us']
        out.append(dict(step=t,totals=dict(counters),store_bytes=checked(record['store_bytes']),
                        records={k:dict(v) for k,v in buckets.items()}))
    return out,keys


def summarize(root,tag='series1'):
    location=root/'export/factorial'/tag
    meta=load(location/'run.json')
    kept=(3,) if meta['scope']=='smoke' else K
    check((meta['scope']=='technical' or kept==(3,)) and meta['snapshots']==list(kept)
           and meta['probe']=='direct-api' and meta['product']=='2.7.4' and
           meta['source']==filehash(root/'export/hist02/source-revisions.jsonl')
           and meta['implementation']==filehash(root/'analysis/factorial.py') and
           meta['start']<meta['end'],'technical run metadata')
    sequence=list(frames(root))[:kept[-1]]
    seen=set()
    counts={}
    for c in CELLS:
        path=location/(c+'.jsonl')
        check(filehash(path)==meta['files'][c],'technical observations digest')
        counts[c],keys=cell_totals(rows(path),sequence,kept,c)
        check(seen.isdisjoint(keys),'reused task identity')
        seen.update(keys)
    for k,i in enumerate(kept):
        for age in ('all','old','recent'):
            for field in ('files','records','identical','identical_files','missing_files'):
                check(len({counts[c][k]['records'][age].get(field,0) for c in CELLS})==1,'different ground truth')
    return dict(scope=meta['scope'],version=meta['product'],watch_slots=SLOTS,points=list(kept),
         tasks=len(seen),queries=sum(kept)*len(CELLS),cells=counts)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('tag')
    parser.add_argument('--execute',action='store_true')
    parser.add_argument('--smoke',action='store_true')
    args=parser.parse_args()
    result=execute(ROOT,args.tag,args.smoke) if args.execute else summarize(ROOT,args.tag)
    for cell,points in result['cells'].items():
        print(cell,points[-1]['totals'],points[-1]['records']['all'])
    print('measurements',result['tasks'],result['queries'],digest(result))


if __name__=='__main__':main()
