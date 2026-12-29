"""Автономные чтения на одноразовых копиях. Ни запросов к исполнителям, ни записей в исходные профили."""
import argparse
from pathlib import Path
import shutil
import sys
import tempfile
import time
from collections import defaultdict

ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':sys.path[:0]=[str(ROOT/'analysis'),str(ROOT/'lab')]
from common import physical,inventory
from facts import EMPTY, check, data, digest, emit, filehash, load, rows, sha, uniq
import lineage,lookup
from metadata_trace import read_claims


def markers(name,args,value):
    ids=set()
    if name.startswith('mempalace_'):
        ids.update(value.get('chunk_ids',[]))
        for obj in (args,value):
            if obj.get('drawer_id'):ids.add(obj['drawer_id'])
    if name=='continuum_remember' and value.get('task_id'):ids.add(value['task_id'])
    if name=='continuum_task' and value.get('task'):ids.add(value['task']['id'])
    index={digest(s):s for s in ids}
    check(set(index)==lineage.tokens_written(name,args,value),'marker semantics')
    return index


def by_id(root,lab,run,first,primary,plan,arm):
    path=lab/'raw'/run/'profiles'
    index,marker={},{}
    logs=[]
    rid=first
    while rid is not None:
        p=plan[rid]
        check(not p['slot'] and p['arm']==arm and rid not in logs,'not the origin chain')
        logs.append(rid)
        rid=p['parent']
    pinned=set(lineage.line_keys((root/'reg'/run/'engine/handoff.md').read_text('utf8')))
    for rid in reversed(logs):
        step=plan[rid]['step']
        r=primary[rid]
        folder=path/rid[:20]
        check(folder.resolve()==folder and sha(physical(folder))==r['physical_after'],'profile changed')
        if arm=='B':
            lines=lineage.line_keys((folder/'handoff.md').read_bytes().decode())
            index={k:index.get(k,step) for k in lines if k not in pinned}
        else:
            rec=dict(r,source=str(lab/'raw'/run/'packets'/rid[:20]))
            for c,args,value in lineage.map_actions(rec):
                if not c['write_receipt']:continue
                for k,raw in markers(c['name'],args,value).items():
                    marker[k]=raw
                    if k not in index or arm=='C':index[k]=step
    return index,marker


def material(root,lab,run):
    n=lookup.LEVEL[run]
    primary,plan,cards,origin=lookup.frozen(root,run)
    engine=root/'reg'/run/'engine'
    prior=(engine/'READER.txt').read_text('utf8').split('{{TOOLS_AND_WORKSPACE}}')[0]
    before,after=prior.split('{{VISIBLE_TASK}}')
    prompts,addresses={},{}
    info=dict(level=n,queries=[],arms={})
    for (s,t),meta in sorted(cards.items()):
        r=primary[meta['id']]
        path=lab/'raw'/run/'packets'/meta['id'][:20]/'request.json'
        check(path.resolve()==path and filehash(path)==r['artifacts']['request.json'],'input invitation mismatch')
        inv=load(path)['invitation']
        check(inv.startswith(before) and inv.count(after)==1,'template ambiguity')
        prompt=inv[len(before):].split(after)[0]
        check(any(sha((prompt+e).encode())==meta['task'] for e in ('','\n','\r\n')),'task version')
        q=prompts[s,t]=lookup.query(prompt)
        info['queries'].append(dict(step=s,slot=t,source=meta,phrases={k:digest(v) for k,v in q.items()}))
    for arm in lookup.GROUPS:
        mapping,markers_=by_id(root,lab,run,origin[arm]['parent'],primary,plan,arm)
        info['arms'][arm]=dict(start=origin[arm],by_id=mapping)
        addresses[arm]=markers_
    lookup.protocol(n,cards,origin,info)
    return info,prompts,addresses


def arguments(arm,req,prompts,addresses,version):
    t=req['step'],req['slot']
    style=req['style']
    if style=='address':
        if arm=='B':return 'handoff_read',{}
        code=addresses[arm][req['key']]
        if arm=='C':return 'mempalace_get_drawer',dict(drawer_id=code)
        return 'continuum_context',dict(task_id=code,version=version,conditions=prompts[t]['P'],
                                        for_use=True,limit=5)
    q=prompts[t][style]
    if arm=='B':return 'handoff_search',dict(query=q)
    if arm=='C':
        return 'mempalace_search',dict(query=q,wing='project',candidate_strategy='union',limit=5)
    return 'continuum_recall',dict(query=q,conditions=prompts[t]['P'],version=version,
                                  require_match=True,limit=5)


def projection(name,value):
    if isinstance(value,dict) and 'error' in value:return []
    values={}
    if name.startswith('continuum_'):
        for entry in read_claims(value):
            active=False
            flags=set()
            for item in entry['claims']:
                if item['action']=='use':active=True
                if item['text']:
                    check(item['action']=='use','unknown text exposure')
                    flags.add('text')
                if item['action']=='exclude':flags.add('excluded')
                if item['action']=='recheck' and not item['text']:
                    flags.add('recheck')
                    if any(m['characters']>=32 for m in item['observations']):flags.add('conditions32')
            values[entry['task']]=dict(flags=sorted(flags),authorized=active)
    else:
        for key,_,size,*_ in lineage.returns(name,value):
            values[key]=dict(flags=['text'] if size else [])
    return [dict(id=k,**v) for k,v in values.items()]


def arguments_hash(name,args):
    return digest(dict(name=name,args=args))


def local(root,lab,run):
    info,prompts,addresses=material(root,lab,run)
    folder=root/'export'/run/'lookup-v2'
    check(info==load(folder/'inputs.json'),'wrong lookup binding')
    total=0
    for arm in lookup.GROUPS:
        version=info['arms'][arm]['start']['snapshot']
        queries=list(lookup.request_order(info,arm))
        for rep in (1,2):
            events=rows(folder/(arm+'-'+str(rep)+'.jsonl'))
            check(len(events)==len(queries),'incomplete lookup map')
            for req,item in zip(queries,events):
                name,args=arguments(arm,req,prompts,addresses,version)
                check(item['request']==req and arguments_hash(name,args)==item['input'],'lookup arguments drift')
                total+=1
    return total


def session(run,folder,info,prompts,addresses,arm,rep):
    import controls,dmemory
    engine=ROOT/'reg'/run/'engine'
    folder_key=arm+'-'+str(rep)
    start=info['arms'][arm]['start']
    live=ROOT/'raw'/run
    checkout=live/'checkout'
    parent=start['parent']
    cold=live/'profiles'/parent[:20] if parent else None
    version=start['snapshot']
    expected=start['physical']
    check((sha(physical(cold)) if cold else EMPTY)==expected,'source mismatch before')
    check(digest(inventory(checkout))==start['visible'],'unexpected folder contents')
    written=folder/(folder_key+'.jsonl')
    module,venv=(dmemory,'denv') if arm.startswith('D') else (controls,'cenv')
    initial=time.monotonic_ns()
    sequence=list(lookup.request_order(info,arm))
    with tempfile.TemporaryDirectory(dir=ROOT/'work',prefix='reach-') as name:
        target=Path(name)/'copy'
        if cold:shutil.copytree(cold,target)
        else:target.mkdir()
        check(sha(physical(target))==expected,'clone mismatch')
        with module.Memory(arm,directory=checkout,profile=target,version=version,
                 python=ROOT/'work'/venv/'Scripts/python.exe',
                 weights=Path.home()/'.cache/chroma/onnx_models/all-MiniLM-L6-v2',
                 template=engine/'handoff.md') as api, written.open('xb') as f:
            if arm.startswith('D'):
                check('error' not in api.call('continuum_project',{}),'profile scope')
            for req in sequence:
                operation,args=arguments(arm,req,prompts,addresses,version)
                start_ns=time.monotonic_ns()
                result=api.call(operation,args)
                us=(time.monotonic_ns()-start_ns)//1000
                body=data(result)
                missing=operation=='mempalace_get_drawer' and result=={'error':'Запись не найдена.'}
                event=dict(request=req,input=arguments_hash(operation,args),us=us,bytes=len(body),
                     response=sha(body),hits=projection(operation,result),
                     missing=missing,error=not missing and isinstance(result,dict) and 'error' in result)
                f.write(data(event)+b'\n')
                f.flush()
    elapsed=(time.monotonic_ns()-initial)//1000
    check((sha(physical(cold)) if cold else EMPTY)==expected,'source mismatch after')
    check(digest(inventory(checkout))==start['visible'],'code changed during read')
    lookup.valid(rows(written),sequence,arm)
    print(folder_key,len(sequence),'operations',round(elapsed/1e6,2),'s',flush=True)
    return dict(key=folder_key,visible=start['visible'],before=expected,after=expected,
                elapsed_us=elapsed,sha256=filehash(written))


def execute(run):
    check(ROOT==Path.cwd() and sys.flags.isolated and sys.flags.dont_write_bytecode,'isolated original lab only')
    for f in ('dmemory.py','controls.py','common.py'):
        check(filehash(ROOT/'reg'/run/'engine'/f)==filehash(ROOT/'lab'/f),'adapter version')
    info,prompts,addresses=material(ROOT,ROOT,run)
    folder=ROOT/'export'/run/'lookup-v2'
    folder.mkdir()
    with (folder/'inputs.json').open('xb') as f:f.write(data(info)+b'\n')
    with (folder/'sessions.jsonl').open('xb') as fd:
        for rep in (1,2):
            for arm in lookup.GROUPS:
                seal=session(run,folder,info,prompts,addresses,arm,rep)
                fd.write(data(seal)+b'\n')
                fd.flush()


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('run',choices=lookup.LEVEL)
    a.add_argument('--execute-local',action='store_true')
    a.add_argument('--dry',action='store_true')
    args=a.parse_args()
    if args.dry:
        check(not args.execute_local,'dry or execute only')
        info,_,_=material(ROOT,ROOT,args.run)
        print(args.run,{a:len(list(lookup.request_order(info,a))) for a in lookup.GROUPS})
    else:
        if args.execute_local:execute(args.run)
        report,_=lookup.read(ROOT,args.run)
        check(local(ROOT,ROOT,args.run)==report['completed_calls'],'unmapped call')
        print(args.run,report['completed_calls'],'observations in two copies')
