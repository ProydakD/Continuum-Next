"""Различение head, title, полей текста и условий в реальных ответах D."""
from collections import Counter,defaultdict
from pathlib import Path
import argparse
import re
import sys
ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':sys.path.insert(0,str(ROOT/'analysis'))
from facts import check,digest,emit,filehash,rows,sha,uniq

READ={'continuum_recall','continuum_context'}
HEX=re.compile('[a-f0-9]{64}')


def mark(e):
    conditions=e.get('conditions')
    return dict(conditions=digest(conditions) if conditions else None,
                characters=len(conditions) if isinstance(conditions,str) else 0,
                source=digest(e['source']) if e.get('source') else None)


def write_claims(c,args,result):
    if c['name']=='continuum_remember' and result.get('task_id'):
        return [dict(task=digest(result['task_id']),kind='remember',**mark(args))]
    if c['name']=='continuum_task' and result.get('task'):
        fields=args.get('arguments') or {}
        return [dict(task=digest(result['task']['id']),kind='evidence',**mark(e))
                for e in fields.get('entries',[]) if e['kind']=='evidence']
    return []


def read_claims(result):
    for entry in result.get('current',result).get('matches') or []:
        head=entry.get('head') or ''
        assertions=[]
        for item in entry.get('claims',[]):
            obs=[dict(**mark(m),text=len((m.get('text') or '').encode())) for m in item.get('evidence',[])]
            assertions.append(dict(id=digest(item['id']),action=item['action'],observations=obs,
                                    text=len((item.get('text') or '').encode())))
        yield dict(task=digest(entry['task_id']),head_bytes=len(head.encode()),
                   digest_format=bool(HEX.fullmatch(head)),title_bytes=len((entry.get('title') or '').encode()),
                   claims=assertions)


def relevant(c):
    return not c['error'] and (c['name'] in READ or c['write_receipt'])


def extract(root,lab,run):
    plan=uniq(rows(root/'reg'/run/'plan.jsonl'))
    result=[]
    for r in rows(root/'export'/run/'primary.jsonl'):
        rid=r['id']
        if not plan[rid]['arm'].startswith('D'):continue
        file=lab/r['source']/'trace.jsonl'
        check(filehash(file)==r['artifacts']['trace.jsonl'],'unregistered trace')
        trace=rows(file)
        rows_=dict(id=rid,calls=[])
        for c in r['calls']:
            if not relevant(c):continue
            args=trace[c['seq']]['body']['arguments']
            reply=trace[c['done']]['body']['result']
            check(digest(args)==c['params'] and digest(reply)==c['returned'],'lost binding')
            read=list(read_claims(reply)) if c['name'] in READ else []
            written=write_claims(c,args,reply) if c['write_receipt'] else []
            rows_['calls'].append(dict(call=c['index'],args=c['params'],reply=c['returned'],read=read,written=written))
        result.append(rows_)
    return result


def association(observations,previous,task):
    """Точное совпадение подтвердить отдельно, смысл не восстанавливать по длине строки."""
    traces=[]
    for m in observations:
        if not m['conditions']:continue
        signature=(task,m['conditions'],m['source'])
        for match in previous.get(signature,[]):
            check(m['characters']==match['characters'],'different length for the same condition')
            traces.append(match)
    return traces


def assertions(raw,hits,prior,rid):
    by=iter(hits)
    for operation in raw:
        for record in operation['read']:
            tag=record['task']
            for claim in (record['claims'] or [None]):
                row=next(by,None)
                check(row and row['call']==operation['call'] and row['token']==tag and
                      row['header_bytes']==record['head_bytes'] and
                      row['action']==(claim['action'] if claim else 'no_claim') and
                      row['text_bytes']==(claim['text'] if claim else 0),'different origin markers')
                material=claim['observations'] if claim else []
                observed=association(material,prior,tag) if row['tag']=='prior' else []
                explicit=[m for m in observed if row['by']==m['by'] and m['characters']>=32]
                yield dict(id=rid,call=row['call'],token=tag,claim=claim['id'] if claim else None,
                  prior=row['tag']=='prior',linked=row['target'],lag=row['lag'],by=row['by'],origin=row['step'],
                  title=record['title_bytes']>0,head=record['head_bytes'],head_digest=record['digest_format'],
                  claim_text=row['text_bytes']>0,evidence_text=any(m['text']>0 for m in material),
                  action=row['action'],longest=max((m['characters'] for m in material),default=0),
                  exact=bool(observed),exact_early_32=bool(explicit),
                  matching_first_calls=sorted({m['call'] for m in explicit}))
    check(next(by,None) is None,'unaccounted action')


def update(prior,rid,raw):
    current=prior.copy()
    for c in raw:
        for e in c['written']:
            if not e['conditions']:continue
            key=e['task'],e['conditions'],e['source']
            check(e['kind'] in ('evidence','remember') and type(e['characters']) is int and e['characters']>=0,
                  'untyped observation')
            current[key]=current.get(key,[])+[dict(by=rid,call=c['call'],kind=e['kind'],characters=e['characters'])]
    return current


def aggregate(records):
    sessions=defaultdict(set)
    tasks=defaultdict(set)
    stats=Counter()
    for r in records:
        def inc(key):
            stats[key]+=1
            sessions[key].add(r['id'])
            tasks[key].add(r['token'])
        inc('all')
        if r['head_digest']:inc('digest_head')
        if r['title']:inc('title')
        if r['claim_text']:inc('claim_text')
        if r['evidence_text']:inc('evidence_text')
        if r['action']=='recheck':
            inc('recheck')
            if not r['claim_text']:
                inc('restricted')
                if r['longest']:inc('conditions')
                if r['longest']>=32:inc('long')
                if r['exact']:inc('exact')
                if r['exact_early_32']:inc('exact_early_32')
    return dict(positions=dict(stats),sessions={k:len(v) for k,v in sessions.items()},
                unique_tasks={k:len(v) for k,v in tasks.items()})


def report(root,run):
    folder=root/'export'/run
    plan=rows(root/'reg'/run/'plan.jsonl')
    memory=uniq(rows(folder/'metadata-calls.jsonl'))
    links=uniq(rows(folder/'lineage.jsonl'))
    original=uniq(rows(folder/'primary.jsonl'))
    check(set(memory)=={p['id'] for p in plan if p['arm'].startswith('D') and p['id'] in original},'D coverage')
    histories={}
    tagged=defaultdict(list)
    details=[]
    for p in plan:
        rid=p['id']
        if rid not in memory:continue
        prior=histories[p['parent']] if p['parent'] else {}
        raw=memory[rid]['calls']
        expected=[x for x in original[rid]['calls'] if relevant(x)]
        for c,v in zip(expected,raw,strict=True):
            check(v['call']==c['index'] and v['args']==c['params'] and v['reply']==c['returned'] and
                  (not v['read'] or c['name'] in READ) and (not v['written'] or c['write_receipt']),
                  'wrong call identity')
        rows_=list(assertions(raw,links[rid]['hits'],prior,rid))
        tag=p['role']+':'+p['arm']
        tagged['all'].extend(rows_)
        tagged[tag].extend(rows_)
        for entry in rows_:
            if entry['prior']:
                tagged['prior'].append(entry)
                tagged[tag+':prior'].append(entry)
                if entry['linked']:
                    tagged[tag+':linked'].append(entry)
                    tagged['linked'].append(entry)
                    if entry['lag']>10:
                        tagged['old_linked'].append(entry)
                        tagged[tag+':old_linked'].append(entry)
        details.extend(rows_)
        if p['role']!='probe':histories[rid]=update(prior,rid,raw)
    return dict(appointments=len(memory),by_group={k:aggregate(v) for k,v in tagged.items()}),details


def local(root,lab,run):
    source=extract(root,lab,run)
    check(emit(source)==(root/'export'/run/'metadata-calls.jsonl').read_bytes(),'different D material')
    return len(source)


if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('run')
    a.add_argument('--extract',action='store_true')
    o=a.parse_args()
    if o.extract:
        output=ROOT/'export'/o.run/'metadata-calls.jsonl'
        buf=emit(extract(ROOT,ROOT,o.run))
        if output.exists():check(output.read_bytes()==buf,'changed prior records')
        else:
            with output.open('xb') as f:f.write(buf)
    summary,all_=report(ROOT,o.run)
    print(summary['appointments'],len(all_),digest(summary))
    for k in ('all','old_linked'):
        if k in summary['by_group']:print(k,summary['by_group'][k]['positions'])
