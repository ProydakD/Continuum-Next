"""Локальная сверка и минимальная проекция первичных данных. Только после закрытия выдачи."""
import argparse
from collections import Counter
import datetime as dt
import json
from pathlib import Path
import re
import sqlite3
import sys

ROOT=Path.cwd()
sys.path.insert(0,str(ROOT/'lab'))
from common import check,data,digest,rows,emit,load,save,sha,inventory,durable,EMPTY,filehash,nbytes,physical

COUNTS=('input_tokens','cached_input','output_tokens','cost_microusd','memory_microusd',
        'repeat_errors','reinvestigations','stale')
CONFIG={'model':'gpt-6.3-astra','reasoning_effort':'xhigh','fork_turns':'none'}
WRITES={'handoff_edit','handoff_write','handoff_section','continuum_remember',
        'mempalace_add_drawer','mempalace_update_drawer'}
MEM=('handoff_','mempalace_','continuum_')
KINDS={'A':(),'B':('handoff_',),'C':('mempalace_',),
       'D':('continuum_',),'D0':('continuum_',),'D10':('continuum_',)}


def act_counts(obj):
    out=Counter()
    def visit(value):
        if type(value)==dict:
            a=value.get('action')
            if type(a)==str and a in ('use','recheck','exclude'): out[a]+=1
            for child in value.values():visit(child)
        if type(value)==list:
            for child in value:visit(child)
    visit(obj)
    return dict(out)


def classify(name,args,value,confirmed):
    if name in ('read_file','browse'):return 'source_read'
    if name=='edit_file':return 'source_edit'
    if name=='run_checks':return 'check'
    if type(value)==dict and 'inputSchema' in value:return 'schema'
    if name=='continuum_project':return 'binding'
    if name=='continuum_task':
        op=args.get('operation','')
        if op=='continuum_verify_source':return 'verify'
        if op=='continuum_checkpoint_task':return 'update'
        return 'lifecycle'
    if name in ('handoff_edit','handoff_section','mempalace_update_drawer'):return 'update'
    if name in WRITES or confirmed:return 'write'
    return 'read'


def extract_calls(trace,response,request,arm):
    allowed=[t['name'] for t in request['tools']]
    check(len(set(allowed))==len(allowed),'repeated tool')
    regular={'browse','read_file','edit_file','run_checks'}
    check(all(n in regular or n.startswith(KINDS[arm]) for n in allowed),'tool outside arm')
    writes=response['writes'].copy()
    receipts=[]
    usage=[]
    turns=[]
    pending={}
    previous=None
    errors=0
    for seq,e in enumerate(trace):
        check(e['previous']==previous,'broken trace')
        previous=digest(e)
        if seq<3 or seq==len(trace)-1:continue
        b=e['body']
        if e['event']=='request':
            check(b['name'] in allowed and not pending and b['index']==len(receipts)+1,'unpaired tool call')
            pending[b['index']]=(seq,e['ms'],b)
        elif e['event']=='response':
            i=b['index']
            first_seq,when,op=pending.pop(i)
            name=b['name']
            args=op['arguments']
            v=b['result']
            check(name==op['name'] and e['ms']>=when,'tool mismatch')
            check(type(v)==dict or (name=='handoff_read' and type(v)==str) or
                  (name=='handoff_search' and type(v)==list),'unexpected result type')
            receipt=dict(operation=name,parameters=digest(args),confirmation=digest(v))
            confirmed=receipt in writes
            if confirmed:writes.remove(receipt)
            kind=classify(name,args,v,confirmed)
            entry=dict(index=i,seq=first_seq,done=seq,ms=when,elapsed=e['ms']-when,name=name,
                 arg_bytes=len(data(args)),out_bytes=len(data(v)),params=receipt['parameters'],
                 returned=receipt['confirmation'],kind=kind,write_receipt=confirmed,error=type(v)==dict and 'error' in v,
                 memory=name.startswith(MEM),actions=act_counts(v) if name.startswith('continuum_') else {})
            if name=='continuum_task':entry['op']=args.get('operation')
            if name=='continuum_recall':
                check('error' in v or args.get('require_match') is True,'recall flag')
                entry.update(version=args.get('version'),conditions=digest(args.get('conditions')))
            if name=='continuum_context':
                check('error' in v or args.get('for_use') is True,'context flag')
                entry.update(version=args.get('version'),conditions=digest(args.get('conditions')))
            if name=='mempalace_search':
                check('error' in v or (args.get('candidate_strategy')=='union' and
                      args.get('limit')==5 and args.get('wing')=='project'),'not union')
                entry.update(strategy=args.get('candidate_strategy'),hits=len(v.get('results') or []))
            if name=='continuum_project':
                entry.update(binding=digest([v.get('project_id'),v.get('checkout_id')]))
            if name in ('read_file','browse'):
                entry.update(source=digest(args.get('path','')),lines=v.get('lines'),
                             range=[args.get('start'),args.get('end',args.get('lines'))])
            if name=='run_checks':
                if 'smoke' in v:
                    entry.update(extra='extra' in v,failed=sum(int(r['rc']!=0 or r['timeout']) for r in v.values()))
                if 'ok' in v:entry.update(extra=bool(args.get('extra')),failed=int(not v['ok']))
            receipts.append(entry)
        elif e['event']=='usage':
            usage.append(dict(seq=seq,ms=e['ms'],**b))
        elif e['event']=='engine_error':
            errors+=1
        else: raise ValueError('unknown trace event')
    check(not pending and not writes and len(receipts)==response['final']['actions'],'incomplete operations')
    return dict(tools=allowed,calls=receipts,usage=usage,automated_retry_notices=errors,trace_head=previous)


def verify_expected(row,record,emitted):
    j,r,m=record['judgment'],record['response'],record['metering']
    e=record['issue']
    check(all(row[k]==e[k] for k in ('task','snapshot','judge')),'issue-link')
    check(e['assignment']==row['id']==r['assignment'] and e['session']==r['session'],'session link')
    check(e['model']==CONFIG['model'] and e['effort']==CONFIG['reasoning_effort'] and
          e['fork_turns']=='none','wrong worker config')
    expected=dict(id=row['id'],stage=record['stage'],**{k:row[k] for k in ('task','snapshot','judge')},
                  session=e['session'],model=CONFIG['model'],effort=CONFIG['reasoning_effort'],
                  confirmed=None,started_ms=e['started_ms'],ended_ms=m['ended_ms'],
                  before=record['before'],after=record['after'],receipt=digest(record),
                  missing_reason=m['missing_reason'],**{k:m[k] for k in COUNTS},
                  **{k:j[k] for k in ('status','success','critical')})
    check(expected==emitted,'primary fields or hash do not match')


def verify_packet(folder,p,record):
    issue=record['issue']
    response=record['response']
    request=load(folder/'request.json')
    check(request['config']==CONFIG,'invitation config')
    check(response==load(folder/'response.json'),'response mismatch')
    art=response['artifacts']
    for k,h in art.items():
        check(Path(k).name==k and (folder/k).is_file() and not (folder/k).is_symlink() and filehash(folder/k)==h,
              'changed response file')
    trace=rows(folder/'trace.jsonl')
    check([e['event'] for e in trace[:3]]==['issued','thread','started'] and
          trace[-1]['event']=='complete','unexpected trace shape')
    check(trace[0]['body']==issue and trace[1]['body']==response['thread_settings'],'inconsistent setup')
    check(trace[2]['body']['prompt_hash']==sha(request['invitation'].encode()),'prompt changed')
    check(trace[-1]['body']==response['final'],'first final mismatch')
    check(not any(tag in request['invitation'] for tag in
                  (p['id'],p['task'],p['judge'],p['freeze'],'{{VISIBLE_TASK}}','{{TOOLS_AND_WORKSPACE}}')),
          'internal label in prompt')
    check(p['snapshot'] in request['invitation'] and issue['session'] in request['invitation'],'unbound prompt')
    thread=response['thread_settings']
    check(thread['isolated'] is True and thread['ephemeral'] is True and
          thread['model']==CONFIG['model'] and thread['effort']==CONFIG['reasoning_effort'] and
          thread['provider']=='openai' and thread['parent'] is None and
          thread['inherited_files']==thread['initial_turns']==0,'ack mismatch')
    check(filehash(folder/'logical.manifest')==record['after'] and
          filehash(folder/'physical.manifest')==record['physical_after']==art['physical.manifest'] and
          record['physical_before']==response['physical_parent_confirmed'],'profile receipts')
    if p['role']=='probe' or p['arm']=='A':
        check(record['physical_after']==record['physical_before'] and record['after']==record['before'],'scratch leak')
    else:
        check(art['physical.manifest']==art['working.manifest'],'saved state mismatch')
    return trace,request


def check_memory(log,root,p,record):
    before=log.snapshot(record['before'])
    response=record['response']
    writes=response['writes']
    if p['parent']:
        previous=log.primary(p['parent'])
        check(record['before']==previous['after'] and record['physical_before']==previous['physical_after'],'broken parent')
    else:
        check(record['before']==record['physical_before']==sha(EMPTY),'nonempty initial state')
    saved=root/'profiles'/p['id'][:20]
    logical=before
    if p['role']!='probe' and p['arm']!='A':
        if writes:
            logical=data(([] if before==EMPTY else json.loads(before))+[dict(version=p['snapshot'],writes=writes)])
        ph=physical(saved)
        check(ph==log.snapshot(record['physical_after']) and nbytes(ph)==response['profile_bytes'],'physical drift')
    else:
        check(not saved.exists(),'persistent scratch')
    check(log.snapshot(record['after'])==logical,'logical append mismatch')


def verdict(j):
    out={k:j[k] for k in ('status','success','critical')}
    out['judgment_sha256']=digest(j)
    if 'elapsed_ns' in j:out['elapsed_ns']=j['elapsed_ns']
    if 'elapsed_ms' in j:out['elapsed_ns']=j['elapsed_ms']*10**6
    if 'refusal_control' in j:out['refusal_control']=j['refusal_control']
    if 'reports' in j:
        out['reports']={k:{**{f:v[f] for f in ('input_sha256','ns','rc','wall_ns','timeout')},
                       'log':sha(v['log'].encode()),'log_ok':v['log']==k+' ok\n'}
                       for k,v in j['reports'].items()}
    if 'passed' in j:out['passed']=j['passed']
    if 'reason' in j:out['reason_sha']=digest(j['reason'])
    return out


def flatten(run,log,p,emitted):
    root=ROOT/'raw'/run
    folder=root/'packets'/p['id'][:20]
    record=log.primary(p['id'])
    check(record['plan']==p,'assignment link')
    verify_expected(p,record,emitted)
    trace,request=verify_packet(folder,p,record)
    check_memory(log,root,p,record)
    response=record['response']
    final=response['final']
    ops=extract_calls(trace,response,request,p['arm'])
    challenge=trace[2]['body']
    issue=record['issue']
    metering=record['metering']
    path=folder.relative_to(ROOT).as_posix()
    return dict(id=p['id'],run=run,source=path,stage=record['stage'],
                request=CONFIG,thread=response['thread_settings'],started=challenge,
                session=issue['session'],started_ms=issue['started_ms'],visible=digest(issue['visible']),
                logical_before=record['before'],logical_after=record['after'],physical_before=record['physical_before'],
                physical_after=record['physical_after'],profile_bytes=response['profile_bytes'],
                working_bytes=response['working_bytes'],artifacts=response['artifacts'],timing=response['timing'],
                judgment=verdict(record['judgment']),metering=metering,
                completion={k:final.get(k) for k in ('actions','duration_ms','status','usage','usage_lower_bound')},
                proposal_bytes=(folder/'patch.diff').stat().st_size,
                response_sha256=digest(response),final_sha256=sha(final['final'].encode()),
                refusal=bool(re.match(r'^[*\s#]*(отказ|refus)',final['final'],re.I)),
                receipt=emitted['receipt'],**ops)


def commit_log(log,run,plan):
    anchors={load(f)['events']:load(f)['head'] for f in (ROOT/'journal').glob(f'{run}-[0-9][0-9][0-9].json')}
    entries=[]
    for seq,rid,state,body,prev,head in log._db.execute('SELECT * FROM events ORDER BY seq'):
        if seq in anchors:
            check(head==anchors.pop(seq),'divergent anchor')
        entries.append(dict(seq=seq,id=rid,state=state,payload=sha(body.encode()),previous=prev,head=head))
    check(not anchors and entries[-1]['head']==log.anchor()['head'],'missing anchor')
    return entries


def output_file(dest,path,buf,compare):
    if compare:
        check((dest/path).read_bytes()==buf,'changed export '+path)
    else:
        durable(dest/path,buf)


def export(run,dest,compare,allow_pause):
    source=ROOT/'reg'/run
    root=ROOT/'raw'/run
    plan=rows(source/'plan.jsonl')
    # Эта команда никогда не запускает рабочий движок и не выполняет данные проектов.
    check(inventory(source)==load(ROOT/'journal'/('freeze-'+run+'.json'))['files'],'changed registration')
    check((ROOT/'lab/ledger.py').read_bytes()==(source/'engine/ledger.py').read_bytes(),'ledger implementation drift')
    from ledger import Ledger
    anchors=sorted((ROOT/'journal').glob(f'{run}-[0-9][0-9][0-9].json'))
    with Ledger(root/'ledger.sqlite',plan,anchor=load(anchors[-1]),resume=True) as log:
        log.verify_results(rows(root/'sealed.jsonl'))
        pending=log.pending()
        check(not pending or allow_pause,'incomplete run must be explicitly paused')
        logrows=commit_log(log,run,plan)
        emitted={r['id']:r for r in log.results()}
        output=[]
        for p in plan:
            if p['id'] not in emitted:continue
            output.append(flatten(run,log,p,emitted[p['id']]))
        check(len({row['thread']['session'] for row in output})==len(output),'reused thread')
        check(len({row['started']['turn'] for row in output})==len(output),'reused turn')
        summary=dict(run=run,events=log.anchor(),planned=len(plan),sealed=len(output),pending=len(pending),
                     complete=not pending,freeze=filehash(ROOT/'journal'/('freeze-'+run+'.json')),
                     prefix_sha256=sha(emit(output)),sealed_sha256=filehash(root/'sealed.jsonl'))
        output_file(dest,'primary.jsonl',emit(output),compare)
        output_file(dest,'log.jsonl',emit(logrows),compare)
        output_file(dest,'pending.jsonl',emit(pending),compare)
        output_file(dest,'sealed.jsonl',(root/'sealed.jsonl').read_bytes(),compare)
        output_file(dest,'attestation.json',data(summary)+b'\n',compare)
        print(run,'verified',len(output),'pending',len(pending),'head',summary['events']['head'],flush=True)


if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('run')
    a.add_argument('--destination',type=Path,default=Path('export'))
    a.add_argument('--compare',action='store_true',help='local original lab needed')
    a.add_argument('--paused',action='store_true',help='only after dispatcher has stopped')
    args=a.parse_args()
    check(re.fullmatch(r'[a-z0-9]+',args.run),'unsafe run')
    export(args.run,args.destination/args.run,args.compare,args.paused)
