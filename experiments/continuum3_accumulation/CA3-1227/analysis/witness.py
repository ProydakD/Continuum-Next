"""Повтор независимой приёмки на точной проекции брокера, без модельных запросов."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import difflib
import importlib.util
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace
sys.path.insert(0,str(Path('field').resolve()))
import actions
from common import sha,digest,rows,emit,filehash,check,save,durable,load,data,ms


def resolved(project):
    root=Path('roles')/('bridge_'+project)
    sys.path.insert(0,str(root.resolve()))
    import bridge
    spec=importlib.util.spec_from_file_location('reference',root/'replay.py')
    helper=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    return bridge,helper


def arm_changes(project,helper,store,key):
    if project=='p02':
        variants=helper.variants(store,key)
        return {'parent':{},'reference':variants['reference'],'wrong':variants['partial']}
    return {arm:helper.arm_edit(key,arm) for arm in ('parent','reference','wrong')}


def substitutions(path,old,target):
    # Лишь проверка выразимости уже существующего решения; содержание не передаётся исполнителю.
    a,b=old.splitlines(keepends=True),target.splitlines(keepends=True)
    ops=difflib.SequenceMatcher(None,a,b).get_opcodes()
    edits=[]
    code=old
    for op,i,j,k,l in reversed(ops):
        if op=='equal':continue
        pos=sum(len(x) for x in a[:i])
        removed=''.join(a[i:j])
        check(code[pos:pos+len(removed)]==removed,'unmatched context')
        new=''.join(b[k:l])
        radius=0
        while True:
            left=max(0,pos-radius)
            right=min(len(code),pos+len(removed)+radius)
            search=code[left:right]
            if search and code.count(search)==1:break
            check(radius<=len(code)+1,'context not possible')
            radius=min(len(code)+2,max(12,2*radius)) if radius<len(code) else len(code)+2
            radius=min(len(code),radius) if code else radius
        replace=code[left:pos]+new+code[pos+len(removed):right]
        edits.append(dict(path=path,old=search,new=replace))
        code=code.replace(search,replace,1)
    check(code==target,'edit expression')
    return edits


def example(bridge,row,patch,info):
    vis=bridge.visible(row['key'])
    check(sha(info['task'].encode())==row['base_prompt'],'task drift')
    allowed=info['allowed']
    actions.validate_blobs(vis,allowed)
    check(patch.keys()<=set(allowed),'unwritable witness')
    src={k:raw.decode() for k,raw in vis.items()}
    dst={k:raw.decode() for k,raw in patch.items()}
    work=actions.Copy(src,allowed,SimpleNamespace(tools=[]),None)
    changes=[]
    for p in sorted(dst):
        changes.extend(substitutions(p,src[p],dst[p]))
    res=work.dispatch('edit_file',{'edits':changes})
    ok=bool(res.get('saved')) and work.edits()==dst
    shell=dict(scope_ok=ok,files=len(patch),hunks=len(changes),command_bytes=len(data({'edits':changes})),
               command=digest(changes),lines=sum(actions.changed_lines(src[k],dst[k]) for k in dst),
               visible=digest({k:sha(v) for k,v in vis.items()}))
    if not ok:shell['reason']=res.get('error')
    return shell


def judge(bridge,dest,entry,label,edits,record,project):
    path=dest/f"{entry['step']:03}-{label}.json"
    start=ms()
    trial=dict(id=entry['key'],step=entry['step'],variant=label,judge=record['judge'],
               edit=digest({p:sha(b) for p,b in edits.items()}))
    if path.exists():
        r=load(path)
        check(r['trial']==trial,'invalid reuse')
        return r
    try:
        result=bridge.judge(entry['key'],edits)
        full=(result['evidence'].get('complete') if project=='p05' else
              result['evidence'].get('attempts')==3 and result['evidence'].get('stable'))
        ok=result['success']==int(label=='reference') and bool(full)
        outcome= dict(trial=trial,start=start,ms=ms()-start,ok=ok,assessment=result)
    except Exception as exc:
        outcome=dict(trial=trial,start=start,ms=ms()-start,ok=None,infra=type(exc).__name__,reason=digest(str(exc)))
    save(path,outcome)
    return outcome


def run(proj,revision,threads,mode):
    dest=Path('evidence')/('witness-'+proj+'-'+revision)
    src=Path('private/preflight')/proj/'all1'
    manifests=rows(src/'measurements.jsonl')
    manifest={r['key']:r for r in manifests if not r['slot']}
    cases=[r for r in rows(src/'entries.jsonl') if not r['slot']]
    bridge,helper=resolved(proj)
    check(len(cases)==len(manifest)==200,'wrong evidence list')
    inputs=dict(project=proj,program=filehash(__file__),actions=filehash('field/actions.py'),
                bridge=filehash(bridge.__file__),variants=filehash(helper.__file__),
                enrollment=filehash(src/'entries.jsonl'),signals=filehash(src/'measurements.jsonl'),mode=mode)
    if (dest/'start.json').exists():
        check(load(dest/'start.json')['inputs']==inputs,'different resume configuration')
    else:
        save(dest/'start.json',dict(inputs=inputs,time_ms=ms()))
    store=helper.bench.Store() if proj=='p02' else None
    prepared=[]
    problems=[]
    futures=[]
    try:
        with ThreadPoolExecutor(max_workers=threads) as pool:
            for i,entry in enumerate(cases,1):
                key=entry['key']
                descriptor=bridge.describe(key)
                check(descriptor['judge']==manifest[key]['judge'],'changed judge')
                try:
                    arms=arm_changes(proj,helper,store,key)
                    proof=example(bridge,entry,arms['reference'],descriptor)
                    check(proof['visible']==manifest[key]['visible'],'visible changed')
                except Exception as exc:
                    problems.append(dict(id=key,error=type(exc).__name__,reason=digest(str(exc))))
                    print('materialization failed',i,type(exc).__name__,flush=True)
                    continue
                prepared.append(dict(id=key,step=i,**proof))
                for label,patch in arms.items():
                    if mode=='scope':continue
                    futures.append(pool.submit(judge,bridge,dest,entry,label,patch,descriptor,proj))
                if i%20==0:print('prepared',i,len(problems),flush=True)
            out=emit(prepared)
            info=dest/'scope.jsonl'
            if not info.exists():durable(info,out)
            else:check(info.read_bytes()==out,'different witnesses')
            complete=[]
            for i,future in enumerate(futures,1):
                result=future.result()
                complete.append(result)
                if i%45==0:print('confirmed',i,sum(x['ok'] is True for x in complete),flush=True)
    finally:
        if store:store.close()
    h=digest([r['trial'] for r in complete])
    summary=dict(project=proj,cases=len(cases),attempts=len(complete),trials=h,
                 prepared=len(prepared),problems=problems,representable=sum(e['scope_ok'] for e in prepared),
                 not_representable=[e['step'] for e in prepared if not e['scope_ok']],
                 expected=sum(r['ok'] is True for r in complete),
                 unmatched=[r['trial'] for r in complete if r['ok'] is not True],
                 elapsed_ms=ms()-load(dest/'start.json')['time_ms'],durations=sum(r['ms'] for r in complete))
    if not (dest/'summary.json').exists():save(dest/'summary.json',summary)
    print({k:v if not isinstance(v,list) else len(v) for k,v in summary.items()},flush=True)


if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('project',choices=['p02','p05'])
    a.add_argument('tag')
    a.add_argument('--threads',type=int,choices=[1,2,3],default=2)
    a.add_argument('--scope-only',action='store_true')
    opt=a.parse_args()
    check(opt.tag.isalnum(),'tag')
    run(opt.project,opt.tag,opt.threads,'scope' if opt.scope_only else 'all')
