"""Обязательства по watch и затраты на повторные команды. Только закрытые назначения."""
from __future__ import annotations

import argparse
from collections import Counter,defaultdict
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':sys.path.insert(0,str(ROOT/'analysis'))
from facts import check,costs_by_operation,digest,emit,equiv,filehash,rows,sha,short_usage,uniq

CREATE='continuum_create_task'
FINISH='continuum_finish_task'
UNSET='unset'
BAD='invalid'
UNKNOWN='unknown'


def option(opts):
    if 'complete_basis' not in opts:return UNSET
    value=opts['complete_basis']
    return value if type(value) is bool else BAD


def ref(label):
    return digest(label) if type(label) is str and label.strip() else None


def identifiers(values):
    return [ref(x) for x in values] if type(values) is list else [None]


def claim_options(entries):
    if type(entries) is not list:return []
    out=[]
    for e in entries:
        if type(e) is not dict:continue
        if e.get('kind')=='claim':
            out.append(dict(id=ref(e.get('id')),declared=option(e),
                parents=identifiers(e.get('requires',[]))))
    return out


def relevant(call):
    return call['name']=='continuum_task' and call['kind'] in ('lifecycle','update')


def projected(call,events,version):
    args=events[call['seq']]['body']['arguments']
    reply=events[call['done']]['body']['result']
    check(digest(args)==call['params'] and digest(reply)==call['returned'],'unbound task operation')
    task=reply.get('task') or {}
    options=args.get('arguments')
    if not isinstance(options,dict):options={}
    target=ref(options.get('task_id'))
    op=call.get('op')
    if not call['error']:
        actual=ref(task.get('id'))
        check(actual and (op==CREATE or actual==target),'unexpected reply id')
        target=actual
    err=reply.get('error')
    check(bool(err)==call['error'],'unexpected reply marker')
    status='ok' if not err else 'conflict' if 'конфликт' in err else 'invalid'
    expected=options.get('expected_revision')
    return dict(index=call['index'],operation=op,args=call['params'],reply=call['returned'],key=target,
          elapsed_ms=call['elapsed'],result=status,declared=option(options),
          version='absent' if 'version' not in options else 'current' if options['version']==version else 'other',
          provided_conditions=bool(options.get('conditions')),unverified=options.get('unverified') is True,
          expected=expected if type(expected) is int else None,
          revision=task.get('revision'),state=task.get('status'),
          requested=identifiers(options.get('conclusions',[])),claims=claim_options(options.get('entries',[])))


def extract(root,lab,run):
    plan=uniq(rows(root/'reg'/run/'plan.jsonl'))
    out=[]
    for r in rows(root/'export'/run/'primary.jsonl'):
        p=plan[r['id']]
        if not p['arm'].startswith('D'):continue
        calls=[c for c in r['calls'] if relevant(c)]
        trace=lab/r['source']/'trace.jsonl'
        if calls:
            check(filehash(trace)==r['artifacts']['trace.jsonl'],'unregistered trace')
            events=rows(trace)
        out.append(dict(id=r['id'],events=[projected(c,events,p['snapshot']) for c in calls]))
    return out


def union_claims(existing,entries):
    known=existing.copy()
    for c in entries:
        if c['id'] not in known and c['id'] is not None:known[c['id']]=c
        else:known[c['id']]=None
    return known


def policy(task,claims,selected):
    """Trivalent determination, separately for direct conclusions and their closure."""
    if task==UNKNOWN:return 'carried','carried'
    if not selected:return 'empty','empty'
    def collapse(values):
        if True in values:return 'complete'
        if UNKNOWN in values:return UNKNOWN
        return 'ordinary'
    seen=set()
    frontier=list(selected)
    indirect=[]
    direct=[]
    while frontier:
        key=frontier.pop()
        if key in seen:continue
        seen.add(key)
        c=claims.get(key)
        if c is None:
            decision=UNKNOWN
        else:
            flag=c['declared']
            if flag==UNSET:flag=task
            decision=flag if type(flag) is bool else False if flag==UNSET else UNKNOWN
            frontier.extend(c['parents'])
        if key in selected:direct.append(decision)
        indirect.append(decision)
    return collapse(direct),collapse(indirect)


def attempts(log):
    current={}
    known=defaultdict(dict)
    versions={}
    repeats=Counter()
    for v in log:
        key=v['key']
        ok=v['result']=='ok'
        if v['operation']==CREATE and ok:
            check(key and key not in current,'duplicate create')
            current[key]=v['declared']
        merged=union_claims(known[key],v['claims'])
        if v['operation']==FINISH:
            rev,state=versions.get(key,(None,None))
            active=rev is not None and rev==v['expected'] and state=='active'
            task=current.get(key,UNKNOWN)
            direct,closure=policy(task,merged,v['requested'])
            conclusion={k for k in v['requested'] if k is not None}
            flags=[merged[k]['declared'] for k in conclusion if merged.get(k)]
            source='prior' if task==UNKNOWN else 'both' if task is True and True in flags else (
                     'claim' if True in flags else 'task' if task is True else 'neither')
            yield dict(index=v['index'],key=key,result=v['result'],active_revision=active,
                       task_flag=task,source=source,explicit_false=False in flags,
                       direct=direct,closure=closure,version=v['version'],
                       conditions=v['provided_conditions'],unverified=v['unverified'],
                       retry=bool(key and repeats[key]),ms=v['elapsed_ms'])
            repeats[key]+=1
        if ok:
            known[key]=merged
            versions[key]=v['revision'],v['state']


def repeated(root):
    table={}
    for entry in rows(root/'export/dev1/finish-repeat.jsonl'):
        x=entry['source']
        for op in x['calls']:
            if op['op']!=FINISH:continue
            key=x['id'],op['index']
            check(key not in table,'duplicate repeat target')
            table[key]=(x['key'],op['status'],op['duration'])
    for r in rows(root/'export/dev1/finish-unavailable.jsonl'):
        key=r['id'],r['index']
        check(key not in table,'duplicate unavailable')
        table[key]=None
    return table


def attributable(r):
    aligned,_=costs_by_operation(r,bool(r['completion']['usage']))
    if not aligned:return {}
    index={}
    for i,c in enumerate(r['calls']):
        if relevant(c) and c['op']==FINISH:
            u=short_usage(r['usage'][i]['last'])
            index[c['index']]=dict(input=u['input'],output=u['output'],cached=u['cached'],
                shadow=equiv(u) if r['metering']['shadow_deci_microusd'] is not None else None)
    return index


def verify_local(root,lab,run):
    selected=extract(root,lab,run)
    check(emit(selected)==(root/'export'/run/'finish-policy.jsonl').read_bytes(),'different task transmissions')
    return len(selected)


def summarize(root,run):
    location=root/'export'/run
    events=uniq(rows(location/'finish-policy.jsonl'))
    primary=rows(location/'primary.jsonl')
    plan=uniq(rows(root/'reg'/run/'plan.jsonl'))
    check(set(events)=={x['id'] for x in primary if plan[x['id']]['arm'].startswith('D')},
          'incomplete D accounting')
    lookup=repeated(root) if run=='dev1' else {}
    groups=defaultdict(Counter)
    tables=defaultdict(lambda:defaultdict(Counter))
    for r in primary:
        if r['id'] not in events:continue
        p=plan[r['id']]
        log=events[r['id']]['events']
        tagged=p['role']+':'+p['arm']
        for c,v in zip([c for c in r['calls'] if relevant(c)],log,strict=True):
            check((v['index'],v['operation'],v['args'],v['reply'],v['elapsed_ms'])==
              (c['index'],c.get('op'),c['params'],c['returned'],c['elapsed']) and
              v['result'] in ('ok','conflict','invalid') and c['error']==(v['result']!='ok'),'unbound operation')
        trial=list(attempts(log))
        bills=attributable(r)
        for group in ('all',tagged):
            stats=groups[group]
            stats.update(appointments=1,operations=len(log),total_ms=sum(v['elapsed_ms'] for v in log),
               created=sum(v['operation']==CREATE and v['result']=='ok' for v in log),
               tasks_with_finish=len({a['key'] for a in trial if a['key']}),
               tasks_with_conflict=len({a['key'] for a in trial if a['key'] and a['result']=='conflict'}),
               appointments_with_finish=int(bool(trial)),appointments_with_conflict=int(any(
                   a['result']=='conflict' for a in trial)))
            for a in trial:
                status=a['result']
                stats.update(finish=1,finish_ms=a['ms'],retry=int(a['retry']),retry_ms=a['ms']*int(a['retry']))
                bill=bills.get(a['index'])
                if bill:
                    for part in ['finish',status]+(['retry'] if a['retry'] else []):
                        for field,value in bill.items():
                            if value is not None:
                                stats[part+'_'+field+'_covered']+=1
                                stats[part+'_'+field]+=value
                stats[status]+=1
                stats[status+'_ms']+=a['ms']
                stats[status+'_active_revision']+=a['active_revision']
                stats[status+'_current_version']+=a['version']=='current'
                stats[status+'_other_version']+=a['version']=='other'
                stats[status+'_explicit_override_false']+=a['explicit_false']
                stats[status+'_conditions']+=a['conditions']
                stats[status+'_unverified']+=a['unverified']
                for variable in ('source','direct','closure'):
                    tables[group][variable+':'+a[variable]][status]+=1
                if group=='all' and run=='dev1':
                    repeat=lookup.pop((r['id'],a['index']))
                    check((repeat is None and a['source']=='prior') or
                          repeat==(a['key'],status,a['ms']),'dev1 replay discrepancy')
    check(not lookup,'missing dev1 repeat')
    return {name:dict(counts=dict(c),policy={k:dict(v) for k,v in tables[name].items()})
             for name,c in groups.items()}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('run')
    parser.add_argument('--extract',action='store_true')
    opt=parser.parse_args()
    if opt.extract:
        output=ROOT/'export'/opt.run/'finish-policy.jsonl'
        encoded=emit(extract(ROOT,ROOT,opt.run))
        if output.exists():check(output.read_bytes()==encoded,'different task records')
        else:
            with output.open('xb') as f:f.write(encoded)
        print(output.name,sha(encoded))
    report=summarize(ROOT,opt.run)
    print(report.get('all'),digest(report))


if __name__=='__main__':main()
