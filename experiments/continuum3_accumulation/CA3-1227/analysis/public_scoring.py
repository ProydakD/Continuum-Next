"""Проверка соответствия внешним сообщениям. Серия отобрана по уже известным исходам."""
from collections import Counter
import datetime as dt
from facts import check,digest,emit,filehash,load,rows,sha,uniq
from public_tasks import selection,SOURCES,FOLDER

AUTHOR='roles/contract_sql/public.jsonl'
COORD='public-coordinates.jsonl'
OUT='public-followup.jsonl'
MODES=('complaint','preserved','preserved_primary')
EMPTY={'unavailable','unstable'}
CODES={'ok','mismatch','loss','reject','empty'}


def validate_request(topic,task):
    check(set(task)=={'issue','url','accessed_utc','references','basis','cases'} and
          task['issue']==topic['issue'] and topic['url']==task['url'] and type(task['issue'])is int,'misbound issue')
    stamp=dt.datetime.fromisoformat(task['accessed_utc'])
    check(stamp.utcoffset()==dt.timedelta(0) and stamp.year==2026,'UTC stamp')
    check(isinstance(task['references'],list) and all(t.startswith('https://')for t in task['references'])
          and isinstance(task['basis'],str) and len(task['basis'])>15,'public attribution')
    cases=task['cases']
    check(type(cases)is list and len(cases)<=2 and len({digest(s)for s in cases})==len(cases),'example count')
    for s in cases:
        check(set(s)=={'sql','expect'} and type(s['sql'])is str and 0<len(s['sql'].strip())<=len(s['sql'])<=500 and
              all(c.isprintable()or c in '\n\t'for c in s['sql']),'unusable statement')
        check(s['expect']in (('clean','warning') if topic['rule']else ('parse',)),'wrong expectation type')


def intake(root):
    topics=rows(root/FOLDER/COORD)
    check(filehash(root/FOLDER/COORD)==load(root/'journal/public-tasks.json')['frozen_files'][SOURCES],'different list')
    cards=selection(root)
    check(len(cards)==len({t['issue']for t in topics})==len(topics),'issue coverage')
    authored=rows(root/AUTHOR)
    table={}
    for topic,task in zip(topics,authored,strict=True):
        validate_request(topic,task)
        table[task['issue']]=(topic,task)
    return {card['step']:(card,why,*table[int(card['issue'])]) for card,why in cards}


def inputs(root):
    folder=root/FOLDER
    plan={(p['step'],p['arm']):p for p in rows(root/'reg/hist02/plan.jsonl')if p['role']=='main'}
    primary=uniq(rows(folder/'primary.jsonl'))
    similarity=uniq(rows(folder/'similarity.jsonl'))
    cards=intake(root)
    for position,(card,why,_,_)in cards.items():
        witness=load(root/'evidence/witness-p02-bridge1'/f'{position:03}-reference.json')
        check(witness['ok'] and witness['trial']['id']==card['key'] and
              witness['trial']['judge']==card['judge'],'reference changed')
        sources={'input':dict(changes=digest({})),'reference':dict(changes=witness['trial']['edit'])}
        for a in 'ABCD':
            rr=plan[position,a]
            rid=rr['id']
            record=primary[rid]
            if record['completion']['status']!='completed':continue
            check(record['judgment']['status']in ('judged','refused') and rr['judge']==card['judge'] and
                  rr['task']==card['task'] and rr['snapshot']==card['snapshot'],'incorrect assignment')
            sources[a]=dict(id=rid,accepted=record['judgment']['success'],status=record['judgment']['status'],
                    changes=digest(similarity[rid]['touched']),patch=record['artifacts']['patch.diff'],
                    receipt=record['response_sha256'],edit=record['artifacts']['changes.json'])
        for source in [position]+[v for v in card['ancestors']if v in cards]:
            origin,_,topic,task=cards[source]
            check(origin['origin_url']==task['url'],'issue coordinate')
            modes=['complaint'] if source==position else ['preserved']
            if source!=position and why['earlier_judge_gap']:modes.append('preserved_primary')
            for mode in modes:
                old=mode=='preserved_primary'
                n=2 if old else len(task['cases'])
                if not n:continue
                guard=bool(not old and topic['rule'] and not any(s['expect']=='warning'for s in task['cases']))
                for label,record in sources.items():
                    yield dict(step=position,earlier=source,mode=mode,arm=label,subject=record,
                           source_issue=topic['issue'],card=card['entry'],visible=card['visible'],
                           article=None if old else digest(task),n=n,guard=guard,
                           script=origin['judge'],expectations=[] if old else [digest(s)for s in task['cases']])


def classify(trials,n):
    check(len(trials)==3,'need three executions')
    for t in trials:
        check(t['status'] in {'assessed','timeout','process','import','control','error'}and
              set(t)=={'status','observed'},'unrecognized outcome')
        values=t['observed']
        if t['status']=='assessed':
            check(len(values)==n and set(values)<=CODES,'unknown check result')
        else:
            check(not values,'execution failed with observed results')
    if any(t['status']!='assessed'for t in trials):return ['unavailable']*n
    return [v[0] if len(set(v))==1 else 'unstable' for v in zip(*(t['observed']for t in trials),strict=True)]


def assess(row,source):
    check(row['source']==source and row['digest']==digest({k:v for k,v in row.items()if k!='digest'}),
          'not bound to complaint')
    for field in ('script','payload','result'):
        check(len(row[field])==64 and all(c in '0123456789abcdef'for c in row[field]),'bad hash')
    check(row['elapsed_ms']>0 and row['started_ms']>0,'no duration')
    observed=classify(row['trials'],source['n']+int(source['guard']))
    return dict(observed=observed[:source['n']],activation=observed[-1]if source['guard']else None)


def contrast(group):
    check('input'in group and 'reference'in group,'missing controls')
    target=group['input']['source']
    mode=target['mode']
    evidence=[v['observed']for v in group.values()]
    check(len({g['script']for g in group.values()})==1 and all(len(v)==target['n']for v in evidence),'test drift')
    for i in range(target['n']):
        values={a:g['observed'][i] for a,g in group.items()}
        before,after=values['input'],values['reference']
        if before in EMPTY or after in EMPTY:state='control_unknown'
        elif after!='ok':state='historical_miss'
        elif mode=='complaint':state='also_passes' if before=='ok' else 'separating'
        else:state='retained' if before=='ok' else 'not_retained_on_input'
        yield dict(step=target['step'],from_step=target['earlier'],issue=target['source_issue'],mode=mode,
            index=i+1,qualification=state,status=values,
            session={arm:g['source']['subject']['id']for arm,g in group.items()if arm in 'ABCD'},
            activation={arm:g['activation']for arm,g in group.items()} if target['guard']else None)


def report(root):
    scope=intake(root)
    groups={}
    evidence=rows(root/FOLDER/OUT)
    internal=Counter()
    for item,q in zip(evidence,inputs(root),strict=True):
        result=assess(item,q)
        key=q['step'],q['earlier'],q['mode']
        arm=q['arm']
        g=groups.setdefault(key,{})
        check(arm not in g,'duplicate variant')
        g[arm]=dict(result,source=q,script=item['script'])
        internal.update(t['status']for t in item['trials'])
    tests=[p for g in groups.values()for p in contrast(g)]
    def describe(m):
        chosen=[t for t in tests if t['mode']==m]
        return dict(total=len(chosen),first=Counter(t['qualification']for t in chosen if t['index']==1),
                    all=Counter(t['qualification']for t in chosen))
    return dict(sources=len(scope),admitted={s:len(t['cases'])for s,(_,_,_,t)in scope.items()},
          reasons={s:w for s,(_,w,_,_)in scope.items()},bindings=len(evidence),
          executions=dict(internal),time_ms=sum(v['elapsed_ms']for v in evidence),
          postscreened=True,first_outcome_changed=False,by_mode={k:describe(k)for k in MODES},examples=tests)
