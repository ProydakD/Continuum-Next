"""Послесессионная карта видимых возвратов. Совпадение ID/строки не есть доказательство применения."""
from collections import Counter
import json
from pathlib import Path
import sys
import argparse
from facts import check,data,digest,emit,filehash,load,read_run,rows,sha,uniq

ROOT=Path.cwd()
sys.path.insert(0,str(ROOT/'lab'))
from common import durable,physical


def line_keys(text):
    return {sha(s.encode()):len(s.encode()) for s in (line.strip() for line in text.splitlines())
            if len(s)>=32 and not s.startswith('#')}


def returns(name,result):
    if isinstance(result,dict) and 'error' in result:return
    if name.startswith('handoff_'):
        if name=='handoff_read':material=result
        elif name=='handoff_search':material='\n'.join(r['text'] for r in result)
        else:return
        for key,length in line_keys(material).items():
            yield key,'line',length,'exact',None,0
    elif name.startswith('mempalace_'):
        if name=='mempalace_search':
            for e in result.get('results',[]):
                yield digest(e['drawer_id']),'drawer',len((e.get('text') or '').encode()),'returned',e.get('matched_via'),0
        elif name=='mempalace_get_drawer' and 'drawer_id' in result:
            yield digest(result['drawer_id']),'drawer',len((result.get('content') or '').encode()),'returned',None,0
    elif name in ('continuum_recall','continuum_context'):
        for task in result.get('current',result).get('matches') or []:
            key=digest(task['task_id'])
            title=len((task.get('head') or '').encode())
            claims=task.get('claims',[])
            if not claims:
                yield key,'task_without_claim',0,'no_claim',None,title
            for claim in claims:
                size=len((claim.get('text') or '').encode())
                state=claim.get('action')
                check(state in ('use','recheck','exclude'),'unknown memory disposition')
                check(not size or state=='use','shown unapproved claim')
                yield key,'claim',size,state,None,title


def tokens_written(name,args,result):
    if name.startswith('mempalace_'):
        identifiers=set(result.get('chunk_ids',[]))
        for obj in [args,result]:
            if obj.get('drawer_id'):identifiers.add(obj['drawer_id'])
        return {digest(v) for v in identifiers}
    if name=='continuum_remember' and 'task_id' in result:return {digest(result['task_id'])}
    if name=='continuum_task' and 'task' in result:return {digest(result['task']['id'])}
    return set()


def map_actions(primary):
    trace=Path(primary['source'])/'trace.jsonl'
    check(filehash(trace)==primary['artifacts']['trace.jsonl'],'unregistered trace')
    stream=rows(trace)
    for c in primary['calls']:
        if not c['memory']:continue
        args=stream[c['seq']]['body']['arguments']
        result=stream[c['done']]['body']['result']
        check(c['params']==digest(args) and c['returned']==digest(result),'unbound action')
        yield c,args,result


def evaluate(obs,p,r,history,profile_root,pinned):
    # Фиксируется первое наблюдение ID в сохраняемой ветви, для изменяемых C — последняя запись ID.
    arm=p['arm']
    by=history.copy()
    at_entry={v[0] for v in by.values()}
    linked=set(obs['ancestors'])
    raw=[]
    read_ops=[]
    write_ops=[]
    touched=set()
    for c,args,value in map_actions(r):
        name=c['name']
        if c['kind'] in ('read','verify') and not c['error']:
            read_ops.append(c['index'])
            for k,kind,size,state,source,header in returns(name,value):
                if k in pinned:continue
                origin=by.get(k)
                prior=origin[0] if origin else None
                if k in touched:tag='current_write'
                elif origin:tag='prior'
                else:tag='unmatched'
                lag=p['step']-prior if tag=='prior' else None
                if lag is not None:check(lag>=0,'future provenance')
                raw.append(dict(call=c['index'],token=k,object=kind,tag=tag,step=prior,by=origin[1] if origin else None,
                            target=bool(tag=='prior' and prior in linked),lag=lag,action=state,text_bytes=size,
                            header_bytes=header,matched_via=source))
        if c['write_receipt']:
            write_ops.append(c['index'])
            if arm=='B':
                # После перезаписи отличаем реальные строки из входного профиля от новых;
                # изменённый текст попадёт в карту только при переходе между задачами.
                continue
            for key in tokens_written(name,args,value):
                if key not in by or arm=='C':
                    by[key]=(p['step'],p['id'])
                touched.add(key)
    if p['role']!='probe' and arm!='A':
        path=profile_root/p['id'][:20]
        check(sha(physical(path))==r['physical_after'],'mutated physical profile')
        if arm=='B':
            lines=line_keys((path/'handoff.md').read_bytes().decode())
            by={k:by.get(k,(p['step'],p['id']))for k in lines if k not in pinned}
    historical=[x for x in raw if x['tag']=='prior']
    current=[x for x in raw if x['tag']=='current_write']
    linked_hits=[x for x in historical if x['target']]
    paragraphs=[x for x in historical if x['text_bytes']]
    signature=dict(id=p['id'],start_markers=len(history),end_markers=len(by) if not p['slot'] else len(history),
        origin_steps=sorted(at_entry),linked=sorted(linked),matched_sources=sorted(linked&at_entry),
        reads=read_ops,writes=write_ops,prior_n=len(historical),prior_text=len(paragraphs),
        prior_recheck=sum(x['action']=='recheck' for x in historical),prior_head=sum(x['header_bytes']>0 for x in historical),
        lagged_n=sum(x['lag']>10 for x in historical),lagged_text=sum(x['lag']>10 for x in paragraphs),
        linked_n=len(linked_hits),linked_text=sum(x['text_bytes']>0 for x in linked_hits),
        now_n=len(current),now_text=sum(x['text_bytes']>0 for x in current),
        unknown=sum(x['tag']=='unmatched' for x in raw),hits=raw)
    return by,signature


def make(run):
    _,obs,_=read_run(ROOT,run)
    folder=Path('export')/run
    prim=uniq(rows(folder/'primary.jsonl'))
    plan=uniq(rows(Path('reg')/run/'plan.jsonl'))
    profile_root=Path('raw')/run/'profiles'
    dictionary={None:{}}
    pinned=set(line_keys((Path('reg')/run/'engine/handoff.md').read_text('utf8')))
    out=[]
    for item in obs:
        p=plan[item['id']]
        by,signature=evaluate(item,p,prim[item['id']],dictionary[p['parent']],profile_root,pinned)
        if p['role']!='probe' and p['arm']!='A':dictionary[p['id']]=by
        out.append(signature)
    return out


def describe(obs,links):
    index=uniq(links)
    check({x['id'] for x in obs}==set(index),'incomplete link map')
    keys=['prior_n','prior_text','prior_recheck','prior_head','lagged_n','lagged_text',
          'linked_n','linked_text','now_n','now_text','unknown']
    summary={}
    for x in obs:
        z=index[x['id']]
        check(z['linked']==sorted(x['ancestors']),'changed predecessor')
        label=x['role']+':'+x['arm']
        for target in [label,label+':'+str(x['step']) if x['slot'] else label+':'+x['stratum']]:
            s=summary.setdefault(target,Counter())
            s['n']+=1
            s['linked_opportunity']+=bool(z['linked'])
            s['linked_marker']+=bool(z['matched_sources'])
            s['linked_over10']+=any(x['step']-v>10 for v in z['linked'])
            s['linked_over10_hits']+=any(r['target'] and r['lag']>10 for r in z['hits'])
            s['linked_over10_text']+=any(r['target'] and r['lag']>10 and r['text_bytes'] for r in z['hits'])
            s['read_appointments']+=bool(z['reads'])
            s['write_appointments']+=bool(z['writes'])
            for k in keys:
                s[k]+=z[k]
                s[k+'_sessions']+=int(z[k]>0)
    return {k:dict(v) for k,v in sorted(summary.items())}


if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('runs',nargs='+')
    a.add_argument('--compare',action='store_true')
    opt=a.parse_args()
    for name in opt.runs:
        results=make(name)
        dest=Path('export')/name/'lineage.jsonl'
        if opt.compare:check(dest.read_bytes()==emit(results),'differs')
        else:durable(dest,emit(results))
        print(name,len(results),sum(r['unknown'] for r in results),'unmatched markers',filehash(dest))
