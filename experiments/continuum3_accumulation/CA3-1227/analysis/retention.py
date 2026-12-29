"""Побайтовая сохранность основания на реальных срезах. Не проверка семантики."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from pathlib import Path
import re
import sys
ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':sys.path.insert(0,str(ROOT/'analysis'))
from facts import check,digest,emit,filehash,load,rows,sha,uniq

HISTORIES={'hist02':'p02','hist05':'p05'}


def save_once(path,items):
    body=emit(items)
    if path.exists():check(path.read_bytes()==body,'different retention evidence')
    else:
        with path.open('xb') as f:f.write(body)
    print(path.name,len(items),sha(body))


def participants(root,run):
    return rows(root/'export'/run/'cards.jsonl')


def anonymized(files):
    return {digest(k):v for k,v in files.items()}


def reference_match(root,card,proof):
    location=root/'evidence'/('witness-'+card['project']+'-bridge1')/f"{card['step']:03}-reference.json"
    original=load(location)
    check(original['ok'] and original['trial']['id']==card['key'] and
          original['trial']['judge']==card['judge'] and original['trial']['edit']==digest(proof),
          'different reference witness')


def prepare(root,run):
    """Только локальные происхождение и эталоны. Не читает ответы."""
    from witness import resolved,arm_changes
    project=HISTORIES[run]
    bridge,helper=resolved(project)
    cache=helper.bench.Store() if project=='p02' else None
    material=rows(root/'private'/('locked-'+run)/'metadata.jsonl')
    cards=participants(root,run)
    reports=[]
    earlier={}
    try:
        for record,c in zip(material,cards,strict=True):
            raw=record['visible']
            check(record['card_hash']==c['metadata'] and digest(raw)==c['visible'],'different material')
            current=anonymized(raw)
            reference={}
            if not c['slot']:
                files=arm_changes(project,helper,cache,c['key'])['reference']
                reference={k:sha(v) for k,v in files.items()}
                check(sorted(files)==sorted(c['source_files']),'reference file set')
                reference_match(root,c,reference)
            reports.append(dict(step=c['step'],slot=c['slot'],key=c['key'],card=c['metadata'],
                   visible=c['visible'],fingerprint=digest(current),
                   changed={k:h for k,h in current.items() if earlier.get(k)!=h},
                   removed=sorted(earlier.keys()-current.keys()),after=anonymized(reference)))
            earlier=current
    finally:
        if cache:cache.close()
    check(len(reports)==240,'source length')
    save_once(root/'export'/run/'source-revisions.jsonl',reports)


def ledger(root,run):
    cards=participants(root,run)
    records=rows(root/'export'/run/'source-revisions.jsonl')
    check(len(cards)==len(records)==240,'input cardinality')
    current={}
    maps={}
    references={}
    for c,r in zip(cards,records,strict=True):
        t,s=c['step'],c['slot']
        check((t,s) not in maps and r['step']==t and r['slot']==s and r['key']==c['key'] and
              r['card']==c['metadata'] and r['visible']==c['visible'],'identity mismatch')
        check(set(r['removed'])<=current.keys() and r['removed']==sorted(set(r['removed'])) and
              not set(r['removed'])&r['changed'].keys(),'wrong removals')
        for key in r['removed']:del current[key]
        for k,v in r['changed'].items():
            check(current.get(k)!=v and all(re.fullmatch('[a-f0-9]{64}',a) for a in (k,v)),'bad revision')
            current[k]=v
        check(digest(current)==r['fingerprint'] and len(current)==c['file_count'],'mismatched hash map')
        maps[t,s]=dict(current)
        if not s:
            named={digest(v):v for v in c['source_files']}
            check(named.keys()==r['after'].keys()<=current.keys(),'target paths')
            reference_match(root,c,{named[k]:v for k,v in r['after'].items()})
            references[t]=r['after']
        else:check(not r['after'],'probe overwrites source')
    for t in (10,25,50,100,200):
        control=maps[t+1,0] if t<200 else maps[t,1]
        check(all(maps[t,i]==control for i in range(1,9)),'probes not at common checkout')
    return cards,maps,references


def verify_local(root,lab,run):
    cards,maps,_=ledger(root,run)
    selected=rows(lab/'private'/('locked-'+run)/'metadata.jsonl')
    for c,v in zip(cards,selected,strict=True):
        check(digest(v['visible'])==c['visible'] and anonymized(v['visible'])==maps[c['step'],c['slot']],
              'local view drift')
    return len(cards)


def physical_status(before,reference,current):
    if not current:return 'missing'
    if current==before:return 'same_input'
    if current==reference:return 'official_change'
    return 'different_bytes'


def contrast(early,later,after):
    a=early.keys()
    b=later.keys()
    relation=Counter(physical_status(early[k],h,later.get(k)) for k,h in after.items())
    check(relation.total()==len(after)>0,'no original change')
    unchanged=sum(early[k]==later[k] for k in a&b)
    return dict(files_earlier=len(a),files_later=len(b),same=unchanged,changed=len(a&b)-unchanged,
          removed=len(a-b),added=len(b-a),early_targets=relation,
          all_input_equal=all(later.get(k)==early[k] for k in after),
          all_post_equal=all(later.get(k)==h for k,h in after.items()),
          any_missing=not after.keys()<=b)


def aggregate(obs):
    stats=defaultdict(Counter)
    for r in obs:
        phase=r['kind']
        labels=[phase,phase+':'+r['stratum'],phase+('>10' if r['age']>10 else '<=10')]
        for label in labels:
            v=stats[label]
            v['pairs']+=1
            for key in ['same','changed','added','removed','files_earlier','files_later',
                        'all_input_equal','all_post_equal','any_missing']:
                v[key]+=r[key]
            for k,n in r['early_targets'].items():v['files_'+k]+=n
    return stats


def design(root,run):
    cards,mat,changes=ledger(root,run)
    edges=[]
    for c in cards:
        t,s=c['step'],c['slot']
        # S(200) наблюдается на пробе 1, но не имеет 201-й рабочей задачи.
        if not s:
            later=mat[t+1,0] if t<200 else mat[200,1]
            edges.append(dict(kind='transition',step=t,slot=0,source=t,age=1,stratum=c['stratum'],
                              **contrast(mat[t,0],later,changes[t])))
        for a in c['ancestors']:
            check(1<=a<t or 1<=a==t and s,'future ancestor')
            edges.append(dict(kind='probe' if s else 'main',step=t,slot=s,source=a,age=t-a,stratum=c['stratum'],
                              **contrast(mat[a,0],mat[t,s],changes[a])))
    return dict(run=run,summary=aggregate(edges),comparisons=edges)


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('run',choices=HISTORIES)
    a.add_argument('--extract-sources',action='store_true',help='из исходной лаборатории, только входы')
    opt=a.parse_args()
    if opt.extract_sources:
        check(ROOT==Path.cwd() and (ROOT/'private').is_dir(),'local lab required')
        prepare(ROOT,opt.run)
    result=design(ROOT,opt.run)
    print(opt.run,len(result['comparisons']),digest(result))
    for k in ('transition','main','probe','main>10','probe>10'):
        print(k,result['summary'].get(k))
