"""Разделение длинной слепой описи без изменения критериев и числа голосов на сдачу."""
from __future__ import annotations

import argparse
import math
from pathlib import Path
import re
import sys
ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':sys.path.insert(0,str(ROOT/'analysis'))
from facts import check,data,digest,emit,filehash,load,rows,sha,uniq
import judges

SUITE='histpanel'
MAX=200
ROLE=re.compile('hist_([abc])([1-6])')
COLLECTION={s:'hist_panel_'+s for s in 'abc'}


def partition(index):
    tags=sorted(index)
    n=math.ceil(len(tags)/MAX)
    check(n<=6,'larger than the registered sequence')
    parts=[tags[i*len(tags)//n:(i+1)*len(tags)//n] for i in range(n)]
    check([k for group in parts for k in group]==tags and all(0<len(g)<=MAX for g in parts),'invalid coverage')
    return parts


def sliced(index,target,letters):
    check(set(target)<=set(index),'invalid target')
    return {'hist_'+letter+str(i):[target[tag] for tag in group]
            for letter in letters for i,group in enumerate(partition(target),1)}


def snapshot(index,submissions,layer):
    return dict(suite=SUITE,layer=layer,index=sha(emit(index.values())),capacity=MAX,
        pieces={role:dict(count=len(group),ids=sha(emit(group))) for role,group in submissions.items()})


def record(root,layer):
    return root/'journal'/('panels-'+layer+'.json')


def selection(root,role):
    check(ROLE.fullmatch(role),'invalid panel role')
    return root/'private/segments'/SUITE/(role+'.jsonl')


def material(root,index,layer):
    if layer=='third':
        conflict=root/'private/disputes'/SUITE/'ids.jsonl'
        check(filehash(conflict)==load(root/'journal'/('disputes-'+SUITE+'.json'))['show'],'disputes changed')
        return sliced(index,uniq(rows(conflict)),'c')
    check(layer=='initial','unknown layer')
    return sliced(index,index,'ab')


def prepare(root,layer):
    index=judges.cases(root,SUITE)
    plan=material(root,index,layer)
    for role,group in plan.items():
        judges.write(selection(root,role),emit(group))
        (root/'roles'/role).mkdir(parents=True,exist_ok=True)
        (root/'private'/role).mkdir(exist_ok=True)
    spec=snapshot(index,plan,layer)
    judges.write(record(root,layer),data(spec)+b'\n')
    print(layer,[(name,len(r)) for name,r in plan.items()])


def validate(root,role):
    check(ROLE.fullmatch(role),'role mismatch')
    layer='third' if role.startswith('hist_c') else 'initial'
    rec=load(record(root,layer))
    source=root/'private/masked'/SUITE/'index.jsonl'
    check(rec['index']==filehash(source),'different inventory')
    selected=selection(root,role)
    check(filehash(selected)==rec['pieces'][role]['ids'],'different list')
    subset=uniq(rows(selected))
    check(len(subset)==rec['pieces'][role]['count'],'coverage changed')
    votes=judges.read_judge(root,role,uniq(rows(source)),subset)
    print(role,'valid',len(votes),'of',len(subset))


def original(root,index,roles,letter):
    parts=[]
    metas=[]
    for role,batch in roles.items():
        if not role.startswith('hist_'+letter):continue
        rel=root/'roles'/role
        answers=rel/'verdicts.jsonl'
        notes=rel/'README.md'
        text=answers.read_bytes()
        check(notes.is_file() and len(notes.read_bytes()) and b'\r' not in text and text.endswith(b'\n'),
              role+' UTF-8 LF including final newline required')
        judges.validate(rows(answers),index,{item['id'] for item in batch})
        parts.append(text)
        metas.append(dict(role=role,n=len(batch),answers=filehash(answers),notes=filehash(notes),
                          cases=sha(emit(batch))))
    check(parts,'empty group')
    combined=b''.join(parts)
    return combined,dict(pieces=metas,joined=sha(combined),suite=SUITE,label=letter,
                         total=sum(m['n'] for m in metas),aggregation='verbatim concatenation; no agent')


def combine(root,letter):
    index=judges.cases(root,SUITE)
    layer='third' if letter=='c' else 'initial'
    plan=material(root,index,layer)
    check(load(record(root,layer))==snapshot(index,plan,layer),'different selection')
    body,recorded=original(root,index,plan,letter)
    for m in recorded['pieces']:
        check(m['cases']==filehash(selection(root,m['role'])),'different group file')
    location=root/'roles'/COLLECTION[letter]
    # Независимый от таблицы объединения якорь первичных вкладов до открытия споров.
    judges.write(root/'journal'/('sources-'+COLLECTION[letter]+'.json'),data(recorded)+b'\n')
    judges.write(location/'verdicts.jsonl',body)
    judges.write(location/'sources.json',data(recorded)+b'\n')
    judges.write(location/'README.md',
        ('# Техническая конкатенация\n\nНе новая роль. Без изменения байтов: '+
        ', '.join(v['role'] for v in recorded['pieces'])+'. См. sources.json.\n').encode())
    print(letter,len(recorded['pieces']),recorded['total'],recorded['joined'])


def roles(root,folder):
    if folder not in COLLECTION.values():return []
    names=[p['role'] for p in load(root/'roles'/folder/'sources.json')['pieces']]
    check(all(ROLE.fullmatch(n) for n in names),'invalid role')
    return names


def verify(root,suite):
    location=root/'export/review'/suite
    s=load(location/'source.json')
    if suite!=SUITE:return []
    check(s['roles']==[COLLECTION['a'],COLLECTION['b']] and s['third'] in (None,COLLECTION['c']),'panel identity')
    manifest=load(root/'journal'/('mask-'+suite+'.json'))
    index=uniq(rows(location/'index.jsonl'))
    disputes=uniq(rows(location/'disputes.jsonl'))
    check(len(index)==manifest['aliases'] and bool(disputes)==bool(s['third']),'anonymous universe')
    journal=[r for r in rows(root/'journal/role-events.jsonl') if r['op']=='finish']
    events={x['role']:x for x in journal}
    check(len(events)==len(journal),'duplicate completion')
    groups=[]
    for layer,letters,targets in [('initial','ab',index),('third','c',disputes)]:
        if not targets:continue
        plan=sliced(index,targets,letters)
        check(load(record(root,layer))==snapshot(index,plan,layer),'different selection')
        for side in letters:
            name=COLLECTION[side]
            combined,registered=original(root,index,plan,side)
            sources=root/'roles'/name/'sources.json'
            check(registered==load(sources)==load(root/'journal'/('sources-'+name+'.json')) and
                  combined==(sources.parent/'verdicts.jsonl').read_bytes(),'merged opinion drift')
            groups.extend(registered['pieces'])
    check(len(groups)==len({r['role'] for r in groups}),'reused role')
    for member in groups:
        role=member['role']
        check(events[role]['value']=='roles/'+role+'/README.md','missing role receipt')
    return groups


def local(root,lab):
    for layer in ('initial','third'):
        path=record(root,layer)
        if path.exists():
            for role,m in load(path)['pieces'].items():
                check(filehash(selection(lab,role))==m['ids'],'masked list changed')
    return True


if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('action',choices=['prepare','validate','combine'])
    a.add_argument('name')
    o=a.parse_args()
    if o.action=='prepare':prepare(ROOT,o.name)
    if o.action=='validate':validate(ROOT,o.name)
    if o.action=='combine':
        check(o.name in COLLECTION,'unknown side')
        combine(ROOT,o.name)
