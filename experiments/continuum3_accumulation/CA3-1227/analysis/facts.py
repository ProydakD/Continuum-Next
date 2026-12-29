"""Автономное восстановление расчётных единиц из обезличенных первичных полей, без СУБД и LLM."""
from collections import Counter
import hashlib
import itertools
import json
from pathlib import Path
import re

K=(10,25,50,100,200)
STRATA=('novel','reuse','revised','unrelated')
REQUEST={'model':'gpt-6.3-astra','reasoning_effort':'xhigh','fork_turns':'none'}
EMPTY=hashlib.sha256(b'empty-v1').hexdigest()
MONEY_SCALE=10_000_000
RISK=('repeat_errors','error_opportunity','reinvestigations','useful_checks','stale','rejected',
      'critical','false_refusal','contract_violation','accepted_dependency')
CHAIN=('stored','surfaced','consulted','applied','checked')
METER=('input_tokens','cached_input','output_tokens','cost_microusd','memory_microusd',
        'repeat_errors','reinvestigations','stale')
TOKEN_FIELDS={'input':'inputTokens','cached':'cachedInputTokens','output':'outputTokens',
              'reasoning':'reasoningOutputTokens','written':'cacheWriteInputTokens'}
PREFIXES=('handoff_','mempalace_','continuum_')
STAGES=('planned','issued','response_saved','judged','sealed')


def check(ok,label):
    if not ok:raise ValueError(label)


def norm(o):return json.dumps(o,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(',',':'))
def data(o):return norm(o).encode()
def emit(seq):return b''.join(data(x)+b'\n' for x in seq)
def sha(s):return hashlib.sha256(s).hexdigest()
def digest(o):return sha(data(o))
def filehash(f):return sha(Path(f).read_bytes())


def unique(pairs):
    d=dict(pairs)
    check(len(d)==len(pairs),'duplicate JSON key')
    return d


def parse(s):return json.loads(s,object_pairs_hook=unique)
def rows(path):return [parse(b) for b in Path(path).read_bytes().splitlines()]
def load(path):return parse(Path(path).read_bytes())
def uniq(items,key='id'):
    index={x[key]:x for x in items}
    check(len(index)==len(items),'duplicate '+key)
    return index


def registered(root,run):
    location=root/'reg'/run
    d=load(location/'design.json')
    lock=load(root/'journal'/('freeze-'+run+'.json'))
    for f,h in lock['files'].items():
        check(filehash(location/f)==h,'registration mismatch: '+run+'/'+f)
    check(d['model']==REQUEST['model'] and d['effort']==REQUEST['reasoning_effort'] and
          d['fork_turns']=='none' and d['seed']==274200 and d['checkpoints']==list(K) and
          d['stage']=='dev' and d['run']==run,'registration')
    cases=rows(location/'cases.jsonl')
    check(sha(emit(cases))==d['cases_sha256'] and
          filehash(location/'protocol.json')==d['protocol_sha256'],'unregistered case set')
    official=rows(location/'plan.jsonl')
    expected=[]
    parents={}
    salt=digest(d)
    if d['mode']=='historical':
        horizon=d['horizon']
        points=d['observed_points']
    elif d['mode']=='dev':horizon,points=25,[10,25]
    else:horizon,points=1,[]
    check([(c['step'],c['slot']) for c in cases]==[(t,s) for t in range(1,horizon+1)
             for s in range(9 if t in points else 1)],'missing plan entries')
    check(len({c['task'] for c in cases})==len(cases),'duplicate requirement')
    main={c['step']:c['snapshot'] for c in cases if not c['slot']}
    check(len(set(main.values()))==len(main),'duplicate starting state')
    for k in points:
        b=[c for c in cases if c['slot'] and c['step']==k]
        check(Counter(c['stratum'] for c in b)=={s:2 for s in STRATA},'unbalanced')
        snaps=set(c['snapshot'] for c in b)
        check(len(snaps)==1 and (snaps=={main[k+1]} if k<horizon else not snaps.intersection(main.values())),
              'not the checkpoint state')
    for wave,c in enumerate(cases,1):
        t,s=c['step'],c['slot']
        if not s and t in (16,41,91,191):parents.pop('D10',None)
        arms=list('ABCD')
        if s:arms+=['D0','D10']
        elif any(k>10 and k-9<=t<=k for k in points):arms+=['D10']
        arms.sort(key=lambda a:digest([274200,c['project'],t,s,a]))
        for pos,a in enumerate(arms,1):
            parent=parents.get('D' if a=='D10' and s and t==10 else a)
            v=dict(**c,arm=a,wave=wave,position=pos,parent=parent,freeze=salt,
                   role='probe' if s else 'rebuild' if a=='D10' else 'main')
            rid=digest(v)
            expected.append(v|dict(id=rid))
            if a!='A' and not s:parents[a]=rid
    check(expected==official,'assignment matrix changed')
    cards=rows(root/'export'/run/'cards.jsonl')
    for c,meta in zip(cases,cards,strict=True):
        check(all(meta[k]==v for k,v in c.items()),'card not matched')
        a=meta['ancestors']
        check(all(1<=n<c['step'] for n in a) and meta['age']==max((c['step']-n for n in a),default=None),
              'invalid chronological age')
        if d['mode']=='historical' and c['slot'] and c['stratum']!='novel':
            check(a and (c['step']==10 or meta['age']>10),'control lacks aged precursor')
    return d,official,{(c['step'],c['slot']):c for c in cards}


def events(root,run,d,plan,primary,remaining,attest):
    log=rows(root/'export'/run/'log.jsonl')
    anchor={item['events']:item['head'] for item in
            (load(f) for f in (root/'journal').glob(f'{run}-[0-9][0-9][0-9].json'))}
    k=digest(['runner-v1',d['stage'],sha(emit(plan))])
    counts=Counter()
    known=uniq(plan)
    cursor=0
    by_id=uniq(primary)
    last_seal=0
    order=[]
    for i,r in enumerate(log,1):
        a,state=r['id'],r['state']
        check(i==r['seq'] and r['previous']==k and a in known and counts[a]<5 and STAGES[counts[a]]==state,
              'ledger order')
        p=known[a]
        if state=='planned':
            check(i<=len(plan) and plan[i-1]==p and digest(p)==r['payload'] and
                  digest([i,a,state,norm(p),k])==r['head'],'planned event')
        else:
            check(i>len(plan),'early dispatch')
        if state=='issued':
            check(plan[cursor]['id']==a and (p['position']!=1 or cursor==last_seal),'barrier or order')
            cursor+=1
        if state=='sealed':
            last_seal+=1
            if a in by_id:
                obj={'metering':by_id[a]['metering']}
                check(digest(obj)==r['payload'] and digest([i,a,state,norm(obj),k])==r['head'],'cost log mismatch')
        counts[a]+=1
        k=r['head']
        if i in anchor:check(anchor.pop(i)==k,'journal fork')
    check(not anchor and attest['events']==dict(events=len(log),head=k),'missing anchor')
    check(set(by_id)=={rid for rid,n in counts.items() if n==5},'unaccounted closures')
    check({x['id']:x['state'] for x in remaining}=={rid:STAGES[n-1] for rid,n in counts.items() if n!=5},
          'resume cursor mismatch')
    return counts


def validate_call(row,arm):
    c=row['calls']
    tools=row['tools']
    prefixes={'A':(),'B':('handoff_',),'C':('mempalace_',)}.get(arm,('continuum_',))
    check(len(set(tools))==len(tools) and all(t in ('browse','read_file','edit_file','run_checks')
                   or t.startswith(prefixes) for t in tools),'cross-arm affordance')
    check(len(c)==row['completion']['actions'] and [x['index']for x in c]==list(range(1,1+len(c))),'call count')
    checks=Counter()
    for x in c:
        name=x['name']
        check(name in tools and x['memory']==name.startswith(PREFIXES) and x['done']>x['seq'] and
              x['elapsed']>=0 and x['arg_bytes']>0 and x['out_bytes']>0,'invalid call')
        if name=='mempalace_search':check(x['strategy']=='union' or x['error'],'non-union query')
        checks['calls']+=1
        if x['memory']:
            checks['mem_calls']+=1
            checks['mem_args']+=x['arg_bytes']
            checks['mem_out']+=x['out_bytes']
            checks['mem_ms']+=x['elapsed']
        checks['tool_errors']+=int(x['error'])
        checks['edits']+=int(name=='edit_file')
        checks['file_reads']+=int(name=='read_file')
        if name=='run_checks' and x.get('failed') is not None:
            checks['visible_runs']+=1
            checks['extra_runs']+=int(x['extra'])
            checks['checks_failed']+=x['failed']
            checks['visible_ms']+=x['elapsed']
    for k in ('calls','mem_calls','mem_args','mem_out','mem_ms','file_reads','edits',
              'visible_runs','extra_runs','checks_failed','visible_ms','tool_errors'):
        check(checks[k]==row['metering'][k],'incorrect counter '+k)
    return c


def short_usage(b):
    return {f:b.get(k) for f,k in TOKEN_FIELDS.items()}


def equiv(u):
    if u.get('written')!=0 or None in (u.get('input'),u.get('cached'),u.get('output')):return None
    return 80*(u['input']-u['cached'])+4*u['cached']+400*u['output']


# Только две опечатанные последовательности в hist02. Даже тождественная пара
# на другой выдаче будет отвергнута. Все первичные уведомления неизменны.
REPEATED_USAGE={
    '355dcd437654d5401c57289a0597564e48d6aa85774115f6e4cbbbbc32909d68':
        (31,84,'e24576704ddb8ae950b7fd6369f9c8980dee231e74d3134d78288d71a1b4fcb6',
         '406c5bbed6f52e1e620adfc045d446f6fe714027e9142275dfa193f32cf490c4'),
    '0ef6bf6dd2f7fabb96d8bc5e057e9224ae506aa525c31dfc96ab890c4d8a060b':
        (32,51,'028af0220b172eac7d9abb8cdd88187807ea430802c87eb88178861c2945b266',
         '354701834db5bff1c1988a8be2297d71b8e4cfe51cf6afc5ce0936af01a67044')
}


def receipt_increments(r):
    bills=r['usage']
    if r.get('id') not in REPEATED_USAGE:return bills
    n,second,trace,sequence=REPEATED_USAGE[r['id']]
    check(r['run']=='hist02' and len(bills)==n and
          r['artifacts']['trace.jsonl']==trace and digest(bills)==sequence,
          'different usage notification history')
    a,b=[e for e in bills if e['seq'] in (second-1,second)]
    check((a['seq'],b['seq'])==(second-1,second) and a['ms']<b['ms'] and
          a['last']==b['last'] and a['total']==b['total'],'different duplicate')
    return [e for e in bills if e['seq']!=second]


def receipts(r):
    bills=r['usage']
    last=r['completion']['usage']
    known=last or r['completion']['usage_lower_bound']
    check((bills[-1]['total'] if bills else None)==known and r['metering']['engine_receipts']==len(bills),
          'final counter mismatch')
    total={}
    eligible=True
    for b in receipt_increments(r):
        for label in ('last','total'):
            v=b[label]
            check(all(type(x) is int and x>=0 or x is None for x in v.values()),'negative usage')
            if None not in (v.get('inputTokens'),v.get('outputTokens')):
                check(v['totalTokens']==v['inputTokens']+v['outputTokens'],'invalid token total')
                if v.get('cachedInputTokens') is not None:check(v['cachedInputTokens']<=v['inputTokens'],'cached')
                if v.get('reasoningOutputTokens') is not None:
                    check(v['reasoningOutputTokens']<=v['outputTokens'],'reasoning')
        if b['last'].get('inputTokens') is None or b['last']['inputTokens']>272000:eligible=False
        for key in TOKEN_FIELDS.values():
            if b['last'].get(key) is None or total.get(key,0) is None:
                total[key]=None
            else:
                total[key]=total.get(key,0)+b['last'][key]
                check(total[key]==b['total'][key],'counter drift: '+key)
    raw=short_usage(known or {})
    lower=equiv(raw) if eligible else None
    complete=bool(last)
    m=r['metering']
    check(m['shadow_deci_microusd']==(lower if complete else None),'changed shadow value')
    for a,b in [('input_tokens','input'),('output_tokens','output'),('cached_input','cached'),
                ('reasoning_subset','reasoning'),('cache_write','written')]:
        check(m[a]==(raw[b] if complete else None),'usage mismatch '+a)
    return raw|dict(shadow=lower),complete


def bucket(c):
    if not c['memory']:return c['kind']
    if c['kind']=='read':
        return 'retrieve' if c['name'] in ('continuum_recall','handoff_search','mempalace_search') else 'read'
    return c['kind']


def costs_by_operation(r,complete):
    bills=r['usage']
    calls=r['calls']
    aligned=(complete and len(bills)==len(calls)+1 and
             all(c['done']<bills[i]['seq']<(calls[i+1]['seq'] if i+1<len(calls) else bills[-1]['seq'])
                 for i,c in enumerate(calls)))
    breakdown={}
    seen=set()
    for i,c in enumerate(calls):
        name=bucket(c)
        b=breakdown.setdefault(name,Counter())
        b['events']+=1
        b['errors']+=int(c['error'])
        b['writes']+=int(c['write_receipt'])
        b['ms']+=c['elapsed']
        b['bytes_in']+=c['arg_bytes']
        b['bytes_out']+=c['out_bytes']
        if c['memory']:
            signature=(c['name'],c['params'])
            b['same_request']+=int(signature in seen)
            seen.add(signature)
    if aligned:
        for i,bill in enumerate(bills):
            name=bucket(calls[i]) if i<len(calls) else 'final'
            b=breakdown.setdefault(name,Counter())
            raw=short_usage(bill['last'])
            b.update({k:v for k,v in raw.items() if v is not None})
            if r['metering']['shadow_deci_microusd'] is not None:b['shadow']+=equiv(raw)
    return aligned,breakdown


def evidence(r,p,s,seen,card,bi,si):
    m,j,t=r['metering'],r['judgment'],r['timing']
    rid=r['id']
    a=p['arm']
    check(all(p[k]==s[k] for k in ('id','task','snapshot','judge')) and r['receipt']==s['receipt'] and
          r['session']==s['session'] and s['stage']==r['stage']=='dev','mismatched assignment')
    check((s['model'],s['effort'],s['confirmed'])==(REQUEST['model'],'xhigh',None) and r['request']==REQUEST,
          'wrong model request')
    th=r['thread']
    check(th['model']==s['model'] and th['effort']==s['effort'] and th['provider']=='openai' and
          th['isolated'] is True and th['ephemeral'] is True and th['inherited_files']==th['initial_turns']==0
          and th['parent'] is None,'unconfirmed settings')
    if p['project']!='mi':
        check(th['instructionSources']==th['turns']==th['environments']==[] and th['cwd_match'] is True and
              th['forkedFromId'] is th['parentThreadId'] is th['attachedToThreadId'] is None and
              th['tool_names']==sorted(r['tools']) and th['requested']==REQUEST,'profile isolation receipt')
    for id_ in (rid,r['session'],th['session'],r['started']['turn'],r['receipt']):
        check(id_ and id_ not in seen,'duplicate request, identity or receipt')
        seen.add(id_)
    keys=('thread_start','copy_start','copy_end','memory_start','memory_ready','model_start','model_end',
          'memory_close','memory_closed','client_closed','end')
    clock=[r['started_ms']]+[t[k] for k in keys]
    check(clock==sorted(clock) and t['end']==s['ended_ms']==m['ended_ms'] and s['started_ms']==r['started_ms']
          and s['ended_ms']>s['started_ms'],'timing inconsistency')
    for key,left,right in [('setup_ms','memory_start','memory_ready'),('close_ms','memory_close','memory_closed'),
                           ('model_span_ms','model_start','model_end'),('copy_ms','copy_start','copy_end')]:
        check(t[right]-t[left]==m[key],'timing drift '+key)
    check(m['queue_ms']==t['thread_start']-r['started_ms'],'queue clock')
    for k in ('status','success','critical'):check(s[k]==j[k],'verdict disagreement')
    check(all(m[f]==s[f] for f in METER) and m['api_microusd']==0 and
          m['cost_microusd'] is m['memory_microusd'] is None,'wrong counters')
    check(j['status'] in ('judged','refused','timeout','infra','lost','invalid') and
          j['success'] in (0,1) and not j['critical'] and
          (not j['success'] or j['status']=='judged' and r['proposal_bytes']>0),'wrong acceptance')
    check(s['before']==r['logical_before'] and s['after']==r['logical_after'] and
          s['after']==r['artifacts']['logical.manifest'] and
          r['physical_after']==r['artifacts']['physical.manifest'],'memory receipt')
    if p['parent']:
        old=bi[p['parent']]
        check((s['before'],r['physical_before'])==(old['logical_after'],old['physical_after']),'wrong predecessor')
    else:
        check(s['before']==r['physical_before']==EMPTY,'not empty')
    if a=='A' or p['role']=='probe':
        check(s['before']==s['after'] and r['physical_before']==r['physical_after'],'probe carried forward')
    else:
        check(r['physical_after']==r['artifacts']['working.manifest'],'unsaved working copy')
    calls=validate_call(r,a)
    if a!='A' and p['role']!='probe':
        check((s['before']!=s['after'])==any(c['write_receipt'] for c in calls),'logical write mismatch')
    charge,accounted=receipts(r)
    aligned,groups=costs_by_operation(r,accounted)
    decisions=Counter()
    for c in calls:decisions.update(c['actions'])
    d=dict(id=rid,run=r['run'],project=p['project'],wave=p['wave'],step=p['step'],slot=p['slot'],role=p['role'],
           arm=a,stratum=p['stratum'],position=p['position'],age=card['age'],ancestors=card['ancestors'],
           session=r['session'],receipt=r['receipt'],automatic=j['success'],status=j['status'],
           started_ms=s['started_ms'],ended_ms=t['end'],elapsed=t['end']-s['started_ms'],
           hidden_ns=j.get('elapsed_ns'),recorded=charge,completed_meter=accounted,paired_meter=aligned,
           op=groups,dispositions=decisions,profile_bytes=r['profile_bytes'],scratch_bytes=r['working_bytes'],
           patch_bytes=r['proposal_bytes'],calls=len(calls),read_ops=sum(c['kind']=='source_read' for c in calls),
           searches=sum(c['name']=='browse' for c in calls),supplement=si.get(rid),
           mem_writes=sum(c['write_receipt'] for c in calls),logical_change=int(s['before']!=s['after']),
           notice=r['automated_retry_notices'],mem_access=int(any(c['kind']=='read' for c in calls)),
           **{k:m[k] for k in ('mem_args','mem_calls','mem_ms','mem_out','setup_ms','close_ms','copy_ms',
                                'visible_ms','visible_runs','extra_runs','checks_failed','edits','tool_errors',
                                'queue_ms','model_span_ms','cost_microusd','api_microusd','engine_receipts')})
    return d


def read_run(root,run,seen=None):
    seen=set() if seen is None else seen
    d,plan,cards=registered(root,run)
    folder=root/'export'/run
    primary=rows(folder/'primary.jsonl')
    sealed=rows(folder/'sealed.jsonl')
    pending=rows(folder/'pending.jsonl')
    attest=load(folder/'attestation.json')
    check(sha(emit(primary))==attest['prefix_sha256']==filehash(folder/'primary.jsonl') and
          filehash(folder/'sealed.jsonl')==attest['sealed_sha256'] and
          attest['freeze']==filehash(root/'journal'/('freeze-'+run+'.json')) and
          attest['planned']==len(plan)==len(primary)+len(pending) and attest['pending']==len(pending) and
          attest['sealed']==len(primary)==len(sealed) and attest['complete']==(len(pending)==0),
          'not sealed')
    events(root,run,d,plan,primary,pending,attest)
    bi=uniq(primary)
    official=uniq(sealed)
    supplement=uniq(rows(folder/'s1.jsonl')) if (folder/'s1.jsonl').is_file() else {}
    check(supplement.keys()<=bi.keys(),'foreign supplement')
    if supplement:
        check(run=='dev1' and all(v['prospective'] for v in supplement.values()),'post-hoc secondary tests')
    result=[]
    previous_end=0
    for wave,block in itertools.groupby(plan,key=lambda x:x['wave']):
        items=[]
        planned=list(block)
        for p in planned:
            rid=p['id']
            if rid not in bi:continue
            r=bi[rid]
            check(r['run']==run,'foreign receipt')
            row=evidence(r,p,official[rid],seen,cards[p['step'],p['slot']],bi,
                         {k:v['value'] for k,v in supplement.items()})
            items.append(row)
        if not items:continue
        times=[r['started_ms'] for r in items]
        check(times==sorted(times) and min(times)>=previous_end,'order or barrier violation')
        previous_end=max(r['ended_ms'] for r in items)
        check(len({bi[x['id']]['visible'] for x in items})==1,'different files')
        if items[0]['slot'] and items[0]['step']==10:
            twinned={r['arm']:bi[r['id']]['physical_before'] for r in items if r['arm'] in ('D','D10')}
            check(len(set(twinned.values()))<=1,'identical history check')
        result.extend(items)
    check(len(result)==len(primary),'dropped row')
    return d,result,pending


if __name__=='__main__':
    import sys
    for run in sys.argv[1:]:
        d,obs,pend=read_run(Path.cwd(),run)
        print(run,len(obs),'pending',len(pend),'aligned',sum(r['paired_meter'] for r in obs))
