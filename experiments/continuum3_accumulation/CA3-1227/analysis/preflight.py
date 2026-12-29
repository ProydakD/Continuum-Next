"""Предварительные пересечения, сверка видимой части и новых формулировок до назначений."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import re
import sys
import time
sys.path.insert(0,str(Path('field').resolve()))
import plan
from common import check,digest,sha,load,filehash,rows,emit,save,durable
from actions import validate_blobs

ROOT=Path.cwd()
PRIVATE=ROOT/'private'
ROLES=ROOT/'roles'
EMAIL=re.compile(rb'(?i)(?<![\w.-])[\w.+-]{1,60}@[\w.-]+\.[a-z]{2,}\b')
RISK=re.compile(rb'(?i)\b(?:BEGIN [A-Z ]{0,26}PRIVATE KEY|API[_-]?KEY\s*[:=]\s*["\x27]\w{12,}|[A-Z]:[\\/]users[\\/]|/home/\w+/\.|/Users/\w+/\.|AKIA[A-Z0-9]{16}|ghp_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9_-]{32,})')
TAG=re.compile(r'(?i)(?:\bD10\b|\.work\\|[a-f0-9]{40}\b|Continuum|MemPalace|\bfuture commit\b|\bhidden (?:suite|judge|tests)\b)')
CHK={}


def filtered(s):
    k=sha(s)
    if k not in CHK:
        CHK[k]=[int(bool(rx.search(s))) for rx in (EMAIL,RISK)]
    return CHK[k]


def appendum(project,db,x,report):
    key=x['id']
    prompt=report['task']
    bodyhash=x.get('body_sha256') or x.get('source',{}).get('body_sha256')
    initial=sha(prompt.encode())
    if project=='p05':
        record=db['field'][key]
        path=PRIVATE/'field_p05'/record['meta']
        check(filehash(path)==record['meta_sha256'],'metadata changed')
        work=(path.parent/'task.txt').read_bytes()
        title=prompt.removesuffix(plan.MODS['bridge'].TASK_SUFFIX).encode()
        check(sha(work)==x['task']==record['task'] and work.startswith(title+b'\n'),'changed issue task')
        original=db['titles'][x['issue']]
        check(sha(original.encode())==x['source']['title_sha256'] and original.strip().encode()==title
              and x['technical'] and x['diagnostic'] and x['public_ok'],
              'eligibility or source changed')
        if not x['as_is']:
            a=db['adds'][key]
            check(a['body_sha256']==bodyhash and sha(a['addendum'].encode())==a['addendum_sha256'],'broken clarification')
            prompt=title.decode()+'\n'+a['addendum']+plan.MODS['bridge'].TASK_SUFFIX
    elif project=='p02':
        pr_ok=(x.get('event_margin') is None and x['pr_status']=='missing_open_event' or
               x.get('event_margin') is not None and x['event_margin']>0)
        check(x['ok'] and pr_ok and x['margin_seconds']>0 and not x['hold'],'precondition not met')
        check(initial in (x['base_task'],x['task']),'input task drift')
        if x['task']!=initial:
            a=db['adds'][key]
            check(a['body_sha256']==bodyhash and a['base_task']==initial,'source clarification')
            prompt=prompt.rstrip()+'\n'+a['addition']+'\n'
        check(sha(prompt.encode())==x['task'],'unexpected compiled request')
    else:
        raise ValueError('unsupported project')
    return prompt,initial


def catalog(project,stem,selection):
    directory=PRIVATE/('chronology_'+project)
    if project=='p05':
        source=directory/'diagnostic-links.jsonl'
        supplements=directory/'supplements.jsonl'
        field={r['id']:r for r in rows(ROLES/'field_p05/compatible.jsonl')}
    elif project=='p02':
        source=directory/(stem+selection+'.jsonl')
        supplements=directory/(stem+'supplements.jsonl')
        field={}
    else:
        raise ValueError('unsupported project')
    chronology=rows(source)
    db={'origin':{r['id']:r for r in rows(PRIVATE/'corpus'/project/'deduplicated.jsonl')},
        'adds':{} if project=='p02' and selection=='primary' else {r['id']:r for r in rows(supplements)},'field':field}
    check(len(set(x['issue'] for x in chronology))==len(chronology)<=200,'overlapping tasks')
    check([x['step'] for x in chronology]==list(range(1,len(chronology)+1)),'steps')
    db['history']={r['rev']:r for r in rows(PRIVATE/'corpus'/project/'history.jsonl')}
    db['titles']={r['number']:r['opening_title'] for r in rows(PRIVATE/'corpus'/project/'opening_titles.jsonl')}
    return chronology,db,source,supplements


def main_entries(project,chronology,db):
    keys=set(plan.MODS['bridge'].keys())
    previous=None
    for x in chronology:
        k=x['id']
        check(k in keys,'main bridge key not available: '+k)
        src=db['origin'][k]
        pre,post=(src[s] for s in ('pre_rev','next_rev'))
        check((pre,post)==(x['pre_rev'],x['next_rev']),'revision mismatch')
        head=db['history'][post]
        check(head['parents'][0]==pre and head['index']==src['first_parent_index'] and
              (previous is None or previous<head['index']),'parent ordering')
        previous=head['index']
        ref,=[r for r in src['requirement_refs'] if r['number']==x['issue']]
        original=ref['opened']
        check(ref['event_precedes_change'] and original['file_hour']+3600<=src['earliest_git_timestamp'],
              'opening window')
        details=x['source'] if project=='p05' else x
        check(all(details[k]==original[k] for k in ('title_sha256','body_sha256')),'issue hash mismatch')
        info=plan.MODS['bridge'].describe(k)
        prompt,initial=appendum(project,db,x,info)
        now=sha(prompt.encode())
        a=x.get('ancestor_step')
        if a is not None:
            check(a<x['step'] and x['lag']==x['step']-a,'ancestor chronology')
        check(bool(a)==(x['stratum']!='novel'),'unresolved classification')
        yield dict(key=k,step=x['step'],slot=0,pre_rev=pre,next_rev=post,stratum=x['stratum'],
                   ancestors=[a] if a else [],prompt=prompt,base_prompt=initial,issue=x['issue'],
                   opening=ref['event_source'],url=ref['url'],opening_hour=original['file_hour'],
                   earliest_git=src['earliest_git_timestamp'],body_sha256=original['body_sha256'],
                   title_sha256=original['title_sha256'],history_index=head['index'],proof=digest(x),
                   original=x.get('base_task',x['task']),clarified=initial!=now,source_paths=src['source_paths'],
                   patch_sha256=src['patch_sha256'],delta_sha256=src['code_delta_sha256'],
                   link=x.get('reason_link',x.get('active_reason',x.get('rationale'))),
                   pr_check=x.get('pr_status'),contract=x.get('guarantee',x.get('contract')))


def make_probes(project,main,filespec):
    ps=plan.MODS['probes']
    if project=='p02':
        spec=ps.inventory()
    else:
        spec=rows(filespec)
    check(len(spec)==40,'missing probes')
    out=[]
    for row in spec:
        k=row['step']
        expect=main[k]['key'] if k<len(main) else 'after:'+main[k-1]['key']
        check(row['base_key']==expect,'changed position at '+str(k))
        report=ps.describe(row['key'])
        check(row['task']==sha(report['task'].encode()) and row['judge']==report['judge'],'probe input')
        aa=row.get('ancestors',[row['ancestor']] if row.get('ancestor') else [])
        for ancestor in aa:
            check(main[ancestor['step']-1]['key']==ancestor['id'],'misplaced antecedent')
        out.append(dict(step=k,slot=row['slot'],key=row['key'],stratum=row['stratum'],
                        pre_rev=report['pre_rev'],next_rev=report['next_rev'],base_key=expect,
                        ancestors=[a['step'] for a in aa],link=row['relation'],proof=digest(row)))
    return out


def inspect(sources,spot):
    findings=[]
    out=[]
    failed=[]
    for number,e in enumerate(sources):
        try:
            if spot and number%spot and number!=len(sources)-1:continue
            meta,files,report=plan.metadata(e)
            for k,raw in files.items():
                flags=filtered(raw)
                if any(flags):findings.append([e['key'],k,sha(raw),flags])
            prompt=report['task']+'\n'+report['hints']
            if TAG.search(prompt) or any(filtered(prompt.encode())):
                findings.append([e['key'],'prompt',sha(prompt.encode()),['manual']])
            out.append(dict(step=e['step'],slot=e['slot'],key=e['key'],files=len(files),
                            bytes=sum(map(len,files.values())),visible=digest(meta['visible']),
                            **{k:meta[k] for k in ('judge','task','snapshot','card_hash')}))
        except Exception as exc:
            failed.append(dict(step=e['step'],slot=e['slot'],key=e['key'],error=type(exc).__name__,reason=str(exc)[:240]))
        if number%25==0:print('inputs',number+1,'issues',len(failed),'flags',len(findings),flush=True)
    return out,findings,failed


if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('project',choices=['p02','p05'])
    a.add_argument('revision')
    a.add_argument('--stem',default='')
    a.add_argument('--list',default='primary')
    a.add_argument('--probes',type=str)
    a.add_argument('--spot',type=int,default=0)
    opt=a.parse_args()
    check(re.fullmatch('[a-z0-9-]+',opt.revision),'revision')
    proj=opt.project
    dest=PRIVATE/'preflight'/proj/opt.revision
    check(not dest.exists(),'revision exists')
    started=time.time()
    plan.import_project(proj)
    hist,db,source,additional=catalog(proj,opt.stem,opt.list)
    print(proj,len(hist),'source',source.name,'bridge',len(plan.MODS['bridge'].keys()),flush=True)
    steps=list(main_entries(proj,hist,db))
    probes=make_probes(proj,steps,opt.probes) if opt.probes else []
    elements=sorted(steps+probes,key=lambda e:(e['step'],e['slot']))
    measurements,flags,failed=inspect(elements,opt.spot)
    durable(dest/'entries.jsonl',emit(elements))
    durable(dest/'measurements.jsonl',emit(measurements))
    durable(dest/'flags.jsonl',emit(flags))
    durable(dest/'failed.jsonl',emit(failed))
    summary=dict(project=proj,revision=opt.revision,probes=len(probes),physical=len(measurements),
                 origin=filehash(source),supplements=filehash(additional) if db['adds'] else None,main=len(steps),spot=opt.spot,
                 entries=filehash(dest/'entries.jsonl'),unique_blobs_and_prompts=len(CHK),
                 strata=dict(Counter(x['stratum'] for x in steps)),started=started,seconds=round(time.time()-started,3),
                 flags=len(flags),failures=len(failed),clarified=sum(e['clarified'] for e in steps))
    save(dest/'summary.json',summary)
    print(summary)
