"""Разведочная проверка технических конфликтов на разработке, без переноса чужих профилей."""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':sys.path.insert(0,str(ROOT/'analysis'))
from facts import check,data,digest,emit,filehash,load,rows,sha,uniq

CREATE='continuum_create_task'
FINISH='continuum_finish_task'
OPS={CREATE,'continuum_claim_task','continuum_renew_lease','continuum_checkpoint_task',FINISH}
TYPES={'expected_revision':'revision','task must have a live lease':'lease',
       'unusable conclusion':'applicability','unresolved conclusions':'support',
       'no common conditions':'common_targets','missing required conclusions':'required',
       'verified completion requires':'version','unverified completion requires':'consent',
       'watch source not confirmed':'watch','source changed;':'changed',
       'required watch profile':'watch','reviewed source requires':'reviewed',
       'project version changed':'project','request_key reused':'request_key',
       'verification does not match':'watch'}
WHY={'no_matching_observation','incompatible_conditions_or_version','watch_unconfirmed','delivery_target_missing',
     'required_observation_unconfirmed','unexpected_source','projection_algorithm_changed','projection_changed',
     'origin_unresolved','conditions_unknown','conditions_different','basis_unconfirmed','source_identity_unknown',
     'version_unknown','version_different','prerequisite','withdrawn','proposed','stale','contested','unsupported'}


def projections(root,lab):
    path=root/'export/dev1'
    plan=uniq(rows(root/'reg/dev1/plan.jsonl'))
    cases=[]
    excluded=[]
    for r in rows(path/'primary.jsonl'):
        target=plan[r['id']]
        if not any(c.get('op')==FINISH and c['kind']=='lifecycle' for c in r['calls']):continue
        trace=lab/r['source']/'trace.jsonl'
        check(filehash(trace)==r['artifacts']['trace.jsonl'],'unregistered interactions')
        events=rows(trace)
        groups={}
        for s in r['calls']:
            op=s.get('op')
            if op not in OPS or s['kind'] not in ('lifecycle','update'):continue
            args=events[s['seq']]['body']['arguments']
            reply=events[s['done']]['body']['result']
            check(digest(args)==s['params'] and digest(reply)==s['returned'] and op==args['operation'],'unbound event')
            options=args['arguments']
            tid=options.get('task_id')
            if op==CREATE and not s['error']:
                tid=reply['task']['id']
                check(tid not in groups,'repeated local creation')
                groups[tid]=[]
            if tid not in groups:
                if op==FINISH:excluded.append(dict(id=r['id'],index=s['index'],reason='history-dependent'))
                continue
            err=reply.get('error')
            state='ok' if not err else 'conflict' if 'конфликт' in err else 'invalid'
            task=reply.get('task',{})
            check(bool(err)==s['error'],'response classification mismatch')
            groups[tid].append((dict(index=s['index'],op=op,arguments=s['params'],reply=s['returned'],
                 status=state,task_status=task.get('status'),revision=task.get('revision'),
                 expected=options.get('expected_revision'),conclusions=len(options.get('conclusions',[])),
                 entries=sorted({v.get('kind') for v in options.get('entries',[]) if type(v) is dict}),
                 checks=bool(options.get('strict')),duration=s['elapsed']),options))
        for tid,seq in groups.items():
            if not any(s['op']==FINISH for s,_ in seq):continue
            ident=dict(id=r['id'],step=target['step'],slot=target['slot'],version=target['snapshot'],
                       visible=r['visible'],key=digest(tid),calls=[s for s,_ in seq])
            cases.append((ident,[a for _,a in seq]))
    return cases,excluded


def categorize(result):
    if not result.get('isError'):
        task=result['structuredContent']['task']
        return dict(status='ok',revision=task['revision'],task_status=task['status'],category=None,codes=[])
    payload=result['content'][0]['text'].partition(': ')[2]
    is_conflict=payload.startswith('Conflict:')
    msg=payload.partition(': ')[2] if is_conflict else ''
    reason=next((v for k,v in TYPES.items() if msg.startswith(k)),'unspecified') if is_conflict else 'invalid'
    codes=[]
    if reason=='applicability':
        fields=msg.rsplit(': ',1)[-1].split(', ')
        codes=[x if x in WHY else 'unmapped' for x in fields]
    return dict(status='conflict' if is_conflict else 'invalid',revision=None,task_status=None,
                category=reason,codes=codes)


def execute(m,case,params):
    result=[]
    task=None
    for earlier,opts in zip(case['calls'],params,strict=True):
        op=earlier['op']
        if op==CREATE:
            check(task is None and not result,'first creation only')
        else:
            if task is None:break
            check(digest(opts.get('task_id'))==case['key'],'unrelated task id')
            opts=dict(opts,task_id=task)
        check(op in OPS and opts.keys()<=m._schemas[op]['properties'].keys(),'outside registered tool')
        request={'name':op,'arguments':opts}
        started=time.monotonic_ns()
        raw=m._rpc('tools/call',request)
        new=categorize(raw)
        if op==CREATE and new['status']=='ok':
            task=raw['structuredContent']['task']['id']
        same=all(new[k]==earlier[k] for k in ('revision','task_status','status'))
        result.append(dict(index=earlier['index'],op=op,same=same,**new,
                           ms=(time.monotonic_ns()-started)//10**6,request=digest(request),result=digest(raw)))
        if not same:break
    return result


def repeat(case,params,where,cls):
    signature=digest(case)
    path=where/(signature+'.json')
    if not path.exists():
        t=time.monotonic_ns()
        with tempfile.TemporaryDirectory(dir=where,prefix='mcp-') as name:
            folder=Path(name)
            directory=folder/'checkout'
            directory.mkdir()
            src=ROOT/'private/oracle/cases'/f"{case['step']:03}-{case['slot']}"/'visible'
            files={}
            for leaf in ('streams.py','smoke.py','LICENSE'):
                body=(src/leaf).read_bytes()
                (directory/leaf).write_bytes(body)
                files[leaf]=sha(body)
            check(digest(files)==case['visible'],'wrong checkout')
            with cls('D0',directory=directory,profile=folder/'newprofile',version=case['version'],
                    python=ROOT/'work/denv/Scripts/python.exe',weights=folder,template=folder) as m:
                outcome=execute(m,case,params)
            check(files=={p.name:filehash(p)for p in directory.iterdir()},'checkout changed')
        report=dict(source=case,before=signature,observed=outcome,ms=(time.monotonic_ns()-t)//10**6)
        with path.open('xb') as f:f.write(data(report)+b'\n')
    prior=load(path)
    check(prior['source']==case and prior['before']==signature,'unbound recheck')
    return prior


def report(root):
    path=root/'export/dev1'
    captures=rows(path/'finish-repeat.jsonl')
    omitted=rows(path/'finish-unavailable.jsonl')
    primary=uniq(rows(path/'primary.jsonl'))
    appointments=uniq(rows(root/'reg/dev1/plan.jsonl'))
    registered={(e['id'],c['index']) for e in primary.values() for c in e['calls']
                if c.get('op')==FINISH and c['kind']=='lifecycle'}
    coverage={(e['id'],e['index']) for e in omitted}
    cases=set()
    by_event=Counter()
    codes=Counter()
    by_task=Counter()
    for trial in captures:
        case=trial['source']
        rid=case['id']
        task=(rid,case['key'])
        check(task not in cases and digest(case)==trial['before'],'duplicate repeat')
        cases.add(task)
        entry=appointments[rid]
        check(primary[rid]['visible']==case['visible'] and entry['snapshot']==case['version'] and
              entry['step']==case['step'] and entry['slot']==case['slot'],'wrong starting condition')
        calls={c['index']:c for c in primary[rid]['calls']}
        args=case['calls']
        after=trial['observed']
        check(0<len(after)<=len(args) and all(t['same'] for t in after[:-1]) and
              (len(args)==len(after) or not after[-1]['same']),'divergent follow-up executed')
        previous=None
        by_task['tasks']+=1
        by_task['exact_sequence']+=len(after)==len(args) and all(x['same'] for x in after)
        by_task['elapsed_ms']+=trial['ms']
        task_codes=set()
        conflicts=0
        for i,s in enumerate(args):
            call=calls[s['index']]
            check(call['params']==s['arguments'] and call['returned']==s['reply'] and call['op']==s['op']
                  and call['error']==(s['status']!='ok'),'projection mismatch')
            if i<len(after):
                e=after[i]
                check(e['index']==s['index'] and e['op']==s['op'] and
                      e['same']==all(e[k]==s[k] for k in ('revision','task_status','status')),'comparison drift')
            if s['op']==FINISH:
                key=rid,s['index']
                check(key not in coverage,'repeated attempt key')
                coverage.add(key)
                by_event['observed:'+s['status']]+=1
                if s['status']=='conflict':
                    conflicts+=1
                    by_event['latest_active_revision']+=bool(previous and previous['task_status']=='active'
                                                            and previous['revision']==s['expected'])
                if i<len(after) and e['same']:
                    by_event['reproduced:'+s['status']]+=1
                    if s['status']=='conflict':
                        name=e['category']
                        by_event['type:'+name]+=1
                        codes.update(e['codes'])
                        task_codes.add(name)
                else:by_event['not_replayed_matching']+=1
            if s['status']=='ok':previous=s
        for c in task_codes:by_task['has:'+c]+=1
        by_task['any_conflict']+=int(conflicts>0)
        by_task['multiple_conflict']+=int(conflicts>1)
    check(registered==coverage,'missing finish attempts')
    return dict(observed_all=len(registered),unavailable=len(omitted),by_task=by_task,by_call=by_event,codes=codes)


def verify_local(root,lab):
    cases,skipped=projections(root,lab)
    stored=rows(root/'export/dev1/finish-repeat.jsonl')
    check([x for x,_ in cases]==[y['source'] for y in stored] and skipped==rows(root/'export/dev1/finish-unavailable.jsonl'),
          'recovery origin mismatch')
    return len(cases)


def main():
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('action',choices=['list','execute','check'])
    action=a.parse_args().action
    if action=='check':
        print(report(ROOT))
        return
    check(sys.flags.isolated and sys.flags.dont_write_bytecode and sys.flags.utf8_mode,'use -IB -X utf8')
    check(ROOT==Path.cwd() and filehash(ROOT/'reg/dev1/engine/dmemory.py')==filehash(ROOT/'lab/dmemory.py'),
          'wrong memory adapter')
    active,omitted=projections(ROOT,ROOT)
    print(len(active),'eligible',len(omitted),'omitted',sum(c['op']==FINISH for x,_ in active for c in x['calls']))
    if action=='list':return
    gate=load(ROOT/'journal/finish-protocol.json')
    check(all(filehash(ROOT/k)==h for k,h in gate['frozen_files'].items()),'locked inputs drift')
    sys.path.insert(0,str(ROOT/'reg/dev1/engine'))
    from dmemory import Memory
    from common import durable
    dest=ROOT/'work/finish-recheck'
    dest.mkdir(exist_ok=True)
    evidence=[]
    for i,(case,args) in enumerate(active,1):
        evidence.append(repeat(case,args,dest,Memory))
        if i%10==0:print('checked',i,flush=True)
    for name,value in [('finish-repeat',evidence),('finish-unavailable',omitted)]:
        path=ROOT/'export/dev1'/(name+'.jsonl')
        if path.exists():check(path.read_bytes()==emit(value),'previous output changed')
        else:durable(path,emit(value))
    print(report(ROOT))


if __name__=='__main__':main()
