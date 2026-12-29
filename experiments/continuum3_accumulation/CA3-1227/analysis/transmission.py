"""Отдельный слепой контроль доставки причины: не основной суд и не статистическая выборка."""
import argparse
from collections import Counter
from pathlib import Path
import sys
if __name__=='__main__':sys.path.insert(0,str(Path(__file__).resolve().parent))
from facts import check,digest,emit,filehash,load,rows,uniq

ROOT=Path.cwd().resolve()
ROLES={'cause_sql':('hist02','histpanel'),'cause_esl':('hist05','eslpanel')}
FLAGS=('error_opportunity','repeat_errors','stale')


def chosen(root,role):
    run,suite=ROLES[role]
    opinion=uniq(rows(root/'export/review'/suite/'consensus.jsonl'))
    plan=uniq(rows(root/'reg'/run/'plan.jsonl'))
    cards={(c['step'],c['slot']):c for c in rows(root/'export'/run/'cards.jsonl')}
    result={}
    for arm in 'ABCD':
        keys={i for i in opinion if plan[i]['role']=='main'and plan[i]['arm']==arm}
        wanted={i for i in keys if any(opinion[i][flag]!=0 for flag in FLAGS)}
        remaining=[i for i in keys-wanted if cards[plan[i]['step'],0]['ancestors']]
        control=sorted(remaining,key=lambda i:digest([274200,i]))[:4]
        for rid in wanted.union(control):
            v=opinion[rid]
            result[v['alias']]=dict(id=rid,arm=arm,step=plan[rid]['step'],control=rid in control,
                                    recorded={k:v[k] for k in FLAGS})
    check(len(result)==len({r['id']for r in result.values()}),'alias list')
    return dict(sorted(result.items()))


def list_bytes(selected):
    return emit(dict(id=i)for i in selected)


def prepare(role):
    selection=chosen(ROOT,role)
    target=ROOT/'private'/role/'list.jsonl'
    check(target.resolve()==target and len(selection)>0,'assignment')
    with target.open('xb') as f:f.write(list_bytes(selection))
    print(role,len(selection),filehash(target))


def positioned(x):
    return type(x)is int and x>0


def validate(row,allowed,current,prior_steps):
    check(set(row)=={'id','repeat','stale','evidence'} and isinstance(row['evidence'],str)
          and 15<=len(row['evidence'].strip())<=1250,'event projection '+row['id'])
    for k in ('repeat','stale'):
        v=row[k]
        if v is None or (type(v)is int and v==0):continue
        check(isinstance(v,dict) and set(v)=={'prior','before','seen','after'},'bad event schema '+row['id'])
        p=v['prior']
        check(isinstance(p,str)and p in allowed and positioned(v['before'])and positioned(v['after'])
              and v['before']in prior_steps(p) and v['after']in current,'not a linked pair '+row['id'])
        n=v['seen']
        if n is None:
            check(k=='repeat','stale requires observed link '+row['id'])
        else:
            check(positioned(n)and n<v['after'] and current.get(n)=='note_read','reading order '+row['id'])


def local(root,role):
    _,suite=ROLES[role]
    base=root/'private/masked'/suite
    path=root/'private'/role/'list.jsonl'
    index=uniq(rows(base/'index.jsonl'))
    check(filehash(base/'SHA256SUMS')==load(root/'journal'/('mask-'+suite+'.json'))['inventory'],'mask changed')
    check(path.read_bytes()==list_bytes(chosen(root,role)),'queue changed')
    verdicts=rows(root/'roles'/role/'events.jsonl')
    def item(key):
        p=base/index[key]['file']
        check(p.resolve()==p and filehash(p)==index[key]['sha256'],'evidence')
        return load(p)
    def positions(key):
        return {r['n']:r.get('op') for r in item(key)['evidence']}
    for v,z in zip(verdicts,rows(path),strict=True):
        check(v['id']==z['id'],'order: '+z['id'])
        aliases={o['prior'] for o in item(z['id'])['opportunities'] if o['prior']}
        validate(v,aliases,positions(z['id']),positions)
    print(role,'valid',len(verdicts),filehash(root/'roles'/role/'events.jsonl'))
    return len(verdicts)


def report(root,role):
    run,suite=ROLES[role]
    folder=root/'export'/run
    plan=uniq(rows(root/'reg'/run/'plan.jsonl'))
    signal=uniq(rows(folder/'lineage.jsonl'))
    opinion=uniq(rows(root/'export/review'/suite/'consensus.jsonl'))
    alias={v['alias']:k for k,v in opinion.items()}
    ranked=chosen(root,role)
    labels=rows(root/'roles'/role/'events.jsonl')
    cards={(c['step'],c['slot']):c for c in rows(folder/'cards.jsonl')}
    end={i:r['metering']['calls'] for i,r in uniq(rows(folder/'primary.jsonl')).items()}
    output=[]
    counters={a:Counter()for a in 'ABCD'}
    for v,(i,r)in zip(labels,ranked.items(),strict=True):
        check(i==v['id'],'selection drift')
        current=signal[r['id']]
        links=cards[r['step'],0]['ancestors']
        allowed={s for s,p in alias.items() if plan[p]['role']=='main'and plan[p]['arm']==r['arm']
                 and plan[p]['step']in links and plan[p]['step']<r['step']}
        actions={t:'note_read'if t in current['reads']else '?' for t in range(1,end[r['id']]+1)}
        validate(v,allowed,actions,lambda p:range(1,end[alias[p]]+1))
        count=counters[r['arm']]
        count['included']+=1
        count['controls']+=r['control']
        trace=dict(r,alias=i)
        for k,orig in [('repeat','repeat_errors'),('stale','stale')]:
            suffix=bool(r['recorded'][orig])
            flag=v[k]
            code='unknown' if flag is None else 'absent' if flag==0 else 'seen' if flag['seen'] else 'no_link'
            count[k+'_'+code]+=1
            if suffix:count[k+'_positive_'+code]+=1
            trace[k]=dict(classification=code,earlier=alias[flag['prior']]if flag else None,
                          receipt=flag,positive_before=suffix)
        output.append(trace)
    return dict(by_arm=counters,annotations=output,selected=len(labels),role=role,diagnostic=True,
                selected_sha256=digest(list(ranked)),evidence=filehash(root/'roles'/role/'events.jsonl'))


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('action',choices=['prepare','validate','report'])
    a.add_argument('role',choices=ROLES)
    options=a.parse_args()
    if options.action=='prepare':prepare(options.role)
    elif options.action=='validate':local(ROOT,options.role)
    else:print(report(ROOT,options.role)['by_arm'])
