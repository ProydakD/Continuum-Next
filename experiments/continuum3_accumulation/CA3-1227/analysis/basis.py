"""На каких неизменившихся файлах действительно основывались записи, ID которых вернулся позже."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from pathlib import Path
import re
import sys
ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':sys.path.insert(0,str(ROOT/'analysis'))
from facts import check,digest,emit,filehash,load,read_run,rows,sha,uniq
from retention import anonymized,ledger,physical_status,save_once


def dev_slices(root,local):
    for c in rows(root/'export/dev1/cards.jsonl'):
        t,s=c['step'],c['slot']
        loc=local/'private/oracle/cases'/f'{t:03}-{s}'/'visible'
        table={name:filehash(loc/name) for name in ('LICENSE','smoke.py','streams.py')}
        check(digest(table)==c['visible'],'development visible mismatch')
        yield dict(step=t,slot=s,files=table)


def evidence_one(local,record,events):
    path=local/record['source']/'trace.jsonl'
    check(filehash(path)==record['artifacts']['trace.jsonl'],'unregistered notes')
    stream=rows(path)
    signals={c['index']:c for c in record['calls']}
    markers=[]
    for e in events:
        if e['name']!='continuum_remember' or e['error']:continue
        c=signals[e['index']]
        inp=stream[c['seq']]['body']['arguments']
        out=stream[c['done']]['body']['result']
        check(digest(inp)==e['params'] and digest(out)==e['returned'] and c['name']==e['name'],
              'unbound remember call')
        source=inp.get('source')
        label=inp.get('sha256') or inp.get('version')
        label=label if isinstance(label,str) and re.fullmatch('[a-f0-9]{64}',label) else None
        markers.append(dict(index=e['index'],key=digest(out['task_id']) if out.get('task_id') else None,
                            file=digest(source) if isinstance(source,str) else None,sha256=label))
    return dict(id=record['id'],markers=markers)


def extract(root,local,run):
    folder=root/'export'/run
    primary=uniq(rows(folder/'primary.jsonl'))
    collection=rows(folder/'memory.jsonl')
    for e in collection:
        if e['arm'] in ('D','D10','D0'):
            yield evidence_one(local,primary[e['id']],e['events'])


def verify_local(root,local,run):
    if run=='dev1':
        check(list(dev_slices(root,local))==rows(root/'export/dev1/basis-slices.jsonl'),'development sources')
    actual=list(extract(root,local,run))
    check(actual==rows(root/'export'/run/'basis-markers.jsonl'),'source markers')
    return len(actual)


def slices(root,run):
    if run=='dev1':
        material={(q['step'],q['slot']):q['files'] for q in rows(root/'export/dev1/basis-slices.jsonl')}
        for card in rows(root/'export/dev1/cards.jsonl'):
            check(digest(material[card['step'],card['slot']])==card['visible'],'unregistered snapshot')
        return {k:anonymized(v) for k,v in material.items()},{}
    _,snapshots,official=ledger(root,run)
    return snapshots,official


def inserted(record,entry,changes,view):
    calls={c['index']:c for c in entry['events'] if c['name']=='continuum_remember' and not c['error']}
    check([m['index'] for m in changes['markers']]==list(calls),'missing remember')
    result=[]
    for m in changes['markers']:
        event=calls[m['index']]
        if not m['key'] or not event['write']:continue
        found=m['file'] in view
        exact=found and view[m['file']]==m['sha256']
        check(event['path_in_snapshot']==found and event['source_digest_matches']==exact,
              'invalid submitted evidence')
        result.append(dict(**m,step=entry['step'],by=record['id'],condition=event['conditions'],valid=exact,
                           proposed=event['state']=='proposed'))
    return result


def compare(history,entry,markers,fields,observed,official,view):
    # ID без подтверждения конкретной задачи связываем лишь с источником материала,
    # не приписывая поддержку отдельным утверждениям или действие модели.
    appearances=defaultdict(list)
    for h in markers['hits']:
        if h['tag']=='prior':
            appearances[h['token']].append(h)
    queries={e['index']:e for e in entry['events']}
    sources=[]
    excluded=0
    for key,items in history.items():
        if len(items)!=1:
            excluded+=1
            continue
        origin=items[0]
        if not origin['valid']:continue
        t=origin['step']
        age=entry['step']-t
        check(age>=0 and markers['id']==entry['id']==observed['id'],'crossed note')
        loc=origin['file']
        prior=fields[t,0][loc]
        post=official.get(t,{}).get(loc)
        category=physical_status(prior,post,view.get(loc))
        hits=appearances.get(key,[])
        verified=[]
        for h in hits:
            e=queries[h['call']]
            if h['by']!=origin['by']:continue
            check(e['name'] in ('continuum_recall','continuum_context') and not e['error'] and
                  any(u['key']==key for u in e['tasks']),'unexpected returned task')
            verified.append(h)
        all_calls={h['call'] for h in verified}
        exact=sum(queries[i]['conditions']==origin['condition'] and bool(origin['condition']) for i in all_calls)
        sources.append(dict(earlier=origin['by'],call=origin['index'],step=t,lag=age,
                            target=t in observed['ancestors'],proposed=origin['proposed'],state=category,
                            present_reference=bool(post),indices=sorted(all_calls),same_conditions=exact,
                            actions=Counter(h['action'] for h in verified),
                            text=sum(bool(h['text_bytes']) for h in verified),
                            head=sum(bool(h['header_bytes']) for h in verified)))
    return dict(id=entry['id'],observed_ids=len(history),ambiguous_ids=excluded,
                not_hash_matched=len(history)-excluded-len(sources),pairs=sources)


def groups(summary,current,segment):
    for label in ('all',current['role']+':'+current['arm']):
        x=summary[label]
        x['appointments']+=1
        for k in ('observed_ids','ambiguous_ids','not_hash_matched'):x[k]+=segment[k]
        totals=Counter()
        for p in segment['pairs']:
            status=p['state']
            subkeys=['',status+':']
            if p['lag']>10:subkeys+=['old:',status+':old:']
            if p['target']:subkeys+=['linked:']
            if p['target'] and p['lag']>10:subkeys+=['linked:old:']
            for start in subkeys:
                totals[start+'references']+=1
                totals[start+'proposed']+=int(p['proposed'])
                totals[start+'seen_id']+=bool(p['indices'])
                totals[start+'seen_heading']+=bool(p['head'])
                totals[start+'seen_text']+=bool(p['text'])
                totals[start+'same_conditions']+=bool(p['same_conditions'])
                for code,n in p['actions'].items():totals[start+'action:'+code]+=n
        x.update(totals)
        x['with_source']+=totals['references']>0
        x['with_old_text']+=totals['old:seen_text']>0
        x['with_old_target_text']+=totals['linked:old:seen_text']>0
        x['with_old_target_heading']+=totals['linked:old:seen_heading']>0


def measure(root,run,records):
    fields,official=slices(root,run)
    plan=uniq(rows(root/'reg'/run/'plan.jsonl'))
    links=uniq(rows(root/'export'/run/'lineage.jsonl'))
    memory=uniq(rows(root/'export'/run/'memory.jsonl'))
    annotations=uniq(rows(root/'export'/run/'basis-markers.jsonl'))
    series=[]
    summaries=defaultdict(Counter)
    at={None:{}}
    for r in records:
        if r['arm'] not in ('D','D10','D0'):continue
        rid=r['id']
        p=plan[rid]
        view=fields[p['step'],p['slot']]
        incoming=at[p['parent']]
        signed=inserted(r,memory[rid],annotations[rid],view)
        segment=compare(incoming,memory[rid],links[rid],fields,r,official,view)
        groups(summaries,r,segment)
        series.append(segment)
        if p['role']!='probe':
            later=incoming.copy()
            for item in signed:later[item['key']]=later.get(item['key'],[])+[item]
            at[rid]=later
    check(set(annotations)==set(uniq(series)),'wrong D population')
    return dict(run=run,summary=summaries,observations=series)


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('run',choices=['dev1','hist02','hist05'])
    a.add_argument('--extract',action='store_true')
    opt=a.parse_args()
    _,obs,_=read_run(ROOT,opt.run)
    if opt.extract:
        check(ROOT==Path.cwd() and (ROOT/'private').is_dir() and
              (ROOT/'journal'/f'{opt.run}-closed.json').is_file(),'data not closed')
        if opt.run=='dev1':save_once(ROOT/'export/dev1/basis-slices.jsonl',list(dev_slices(ROOT,ROOT)))
        save_once(ROOT/'export'/opt.run/'basis-markers.jsonl',list(extract(ROOT,ROOT,opt.run)))
    computed=measure(ROOT,opt.run,obs)
    print(opt.run,len(computed['observations']),'D source attestation',digest(computed))
