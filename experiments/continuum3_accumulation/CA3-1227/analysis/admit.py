"""Предрегистрация отдельного случая: сверка допуска, без открытия результатов работников."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import subprocess
import sys
import time
sys.path.insert(0,str(Path('field').resolve()))
import plan
from common import load,rows,filehash,sha,digest,check,save,durable,emit,ms,inventory,POINTS

BASE=Path.cwd()
RESEARCH=['analysis/admit.py','analysis/controls.py','evidence/controls.json','analysis/preflight.py','analysis/witness.py','analysis/probe_scope.py',
          'analysis/overlap.py','evidence/overlap.ru.md','evidence/overlap.json','reg/chronology.md','reg/analysis.md',
          'reg/field-bridge.md','reg/judging.md','reg/oracle-field.md','reg/admission.md',
          'reg/c-requirements.txt','reg/d-requirements.txt','roles/corpus/SHA256SUMS',
          'roles/corpus/reserve.json','roles/red_team_design/REPORT.ru.md','roles/controls/proof.json',
          'evidence/presence2.json','evidence/kit-ready.txt','evidence/baseline.json',
          'evidence/old-recount.txt','evidence/cal1-resources.json','evidence/ref1-resources.json']
PROJECTS={
'p02':dict(run='hist02',scope='individual_case',strata=dict(novel=98,reuse=45,revised=23,unrelated=34),
        lineage='primary',selection='primary',changes=0,steps=2810,
        entries='950a0e8b3bbd7d7b0e681ddefc374d573f8a8cab0903f4429afc195f478f1ca4',
        bridge='48b025a67478103f879e0b818de437aa31210334dce258fd8368dfc11e16cfb4',
        probe='7e4f403f6e30756f1cafb2224f55a6dade854bc9e8a9d05a2b9e45c2fd6b8cf1'),
'p05':dict(run='hist05',scope='diagnostic',strata=dict(novel=78,reuse=59,revised=19,unrelated=44),
        lineage='diagnostic',selection='diagnostic-links',changes=40,steps=6024,
        entries='84d8eb27e53b933aa9d6b28b6a2298eb2733f3ba57c116d32318f812ba9a379f',
        bridge='7b7bdcf5483ec7b2c834f7ab0cb343973fce393b468749fab0b5786635dd6af3',
        probe='v2')}


def relative(p):
    p=Path(p).resolve()
    check(p.is_relative_to(BASE) and p.is_file(),'unresolved source: '+str(p.name))
    return p.relative_to(BASE).as_posix()


def receipts(role):
    directory=Path('roles')/role
    counted=0
    for line in (directory/'SHA256SUMS').read_text('utf-8-sig').splitlines():
        h,s=line.split(maxsplit=1)
        p=Path(s) if s.startswith(('roles/','private/')) else directory/s
        check(not p.is_symlink() and filehash(relative(p))==h,'mismatch '+s)
        counted+=1
    check(counted>0,'empty catalog')
    return counted


def history(proj,spec,entries,registered):
    # Контроль каждой дуги первой родительской цепочки по локальным объектам, без diff и сообщений.
    mains=[e for e in entries if not e['slot']]
    indices={e['history_index']:e for e in mains}
    lo,hi=min(indices),max(indices)
    closed=rows(Path('private/corpus')/proj/'history.jsonl')
    chain=closed[lo:hi+1]
    check(hi-lo+1==len(chain)==spec['steps'] and len(indices)==200,'history size')
    ordered=[closed[e['history_index']]['ct'] for e in mains]
    check(all(a<b for a,b in zip(ordered,ordered[1:])),'clock reversal in chosen tasks')
    span=mains[0]['pre_rev']+'..'+mains[-1]['next_rev']
    raw=subprocess.check_output(['git','-C',f'private/corpus/git/{proj}.git','log','--no-show-signature',
           '--no-decorate','--format=%H %T %ct %P','--first-parent','--reverse',span],timeout=45)
    sequence=[]
    previous=mains[0]['pre_rev']
    for i,(ref,line) in enumerate(zip(chain,raw.decode().splitlines(),strict=True),lo):
        rev,tree,ts,*parents=line.split()
        check(ref['index']==i and ref['rev']==rev and ref['tree']==tree and ref['ct']==int(ts)
              and ref['parents']==parents and parents[0]==previous,'chain broken at '+str(i))
        if i in indices:
            e=indices[i]
            check(e['pre_rev']==previous and e['next_rev']==rev and e['opening_hour']+3600<=e['earliest_git']<=int(ts),
                  'target or temporal mismatch')
        sequence.append([i,previous,rev,tree,indices.get(i,{}).get('key')])
        previous=rev
    if proj=='p02':
        for r,v in zip(registered,sequence,strict=True):
            i,pre,post,tree,key=v
            check((r['index'],r['pre_rev'],r['post_rev'],r['post_tree'])==(i,pre,post,tree),'wrong historical arc')
            check((r['kind']=='task')==bool(key) and (not key or key==r['id']),'wrong transition role')
    else:
        sequence_ids=[]
        for t,(r,e) in enumerate(zip(registered,mains,strict=True),1):
            after=mains[t]['pre_rev'] if t<200 else e['next_rev']
            check((r['step'],r['id'],r['start'],r['solution'],r['after'])==
                  (t,e['key'],e['pre_rev'],e['next_rev'],after),'wrong grouped transition')
            sequence_ids.extend([r['solution']]+[b['rev'] for b in r['commits']])
        check(sequence_ids==[m[2] for m in sequence],'missing commit')
    for e in entries:
        if e['slot']:
            k=e['step']
            check(e['pre_rev']==(mains[k]['pre_rev'] if k<200 else previous),'wrong probe temporal position')
    return dict(git_chain=digest(sequence),first=sequence[0][1],last=previous,transitions=len(sequence),
                omitted=len(sequence)-200,earliest_margin_s=min(x['earliest_git']-x['opening_hour']-3600 for x in mains),
                time_reversals=sum(b['ct']<a['ct'] for a,b in zip(chain,chain[1:])))


def initial(proj):
    spec=PROJECTS[proj]
    src=Path('private/preflight')/proj/'all1'
    chron=Path('private')/('chronology_'+proj)
    selection=chron/(spec['selection']+'.jsonl')
    transitions=chron/(spec['lineage']+'-transitions.jsonl')
    summary=load(src/'summary.json')
    entries=rows(src/'entries.jsonl')
    measures=rows(src/'measurements.jsonl')
    check(summary['physical']==len(entries)==len(measures)==240 and summary['main']==200 and
          summary['probes']==40 and summary['clarified']==spec['changes'] and summary['spot']==0 and
          summary['flags']==summary['failures']==0 and summary['origin']==filehash(selection) and
          summary['entries']==spec['entries']==sha(emit(entries)) and summary['strata']==spec['strata'],
          'preflight drift')
    check(all(sha(x['prompt'].encode())==m['task'] and x['link'] and x['contract']
              if not x['slot'] else x['link'] for x,m in zip(entries,measures,strict=True)),'wording')
    check(len(set(m['judge'] for m in measures))==240 and len(set(m['snapshot'] for m in measures))==201,
          'hidden or snapshot duplicates')
    cfg=dict(project=proj,scope=spec['scope'],horizon=200,probes=list(POINTS),missing=[],run=spec['run'])
    plan.verify_cases(cfg,entries,measures)
    proof=history(proj,spec,entries,rows(transitions))
    proof['checksums']={role:receipts(role) for role in ['corpus','bridge_'+proj,'probes_'+proj]}
    source_paths=[selection,transitions,Path('private/corpus')/proj/'history.jsonl',
                  Path('private/corpus')/proj/'deduplicated.jsonl']
    if proj=='p05':
        source_paths.extend([chron/'supplements.jsonl',chron/'diagnostic.jsonl'])
        check(summary['supplements']==filehash(chron/'supplements.jsonl'),'wrong supplements')
    source_paths.extend(src/k for k in inventory(src))
    for role in ('bridge','probes','field','chronology'):
        d=Path('roles')/(role+'_'+proj)
        source_paths.extend(f for f in d.iterdir() if f.is_file() and (f.suffix in
            ('.md','.json','.jsonl','.py') or f.name in ('CURRENT','ACTIVE','SHA256SUMS')))
    b=Path('roles')/('bridge_'+proj)
    pr=Path('roles')/('probes_'+proj)
    if proj=='p02':
        b_current=(b/'CURRENT').read_text('ascii').strip()
        p_current=(pr/'CURRENT').read_text('ascii').strip()
    else:
        b_current=load(b/'lock.json')['index']
        p_current=(pr/'ACTIVE').read_text('ascii').strip()
        source_paths.extend(pr/'v2'/f for f in ('inventory.jsonl','manifest.json','runs/proof.json'))
    check((spec['bridge'],spec['probe'])==(b_current,p_current),'wrong technical revision')
    mains=[x for x in entries if not x['slot']]
    check(len({x['patch_sha256'] for x in mains})==len({x['issue'] for x in mains})==
          len({x['delta_sha256'] for x in mains})==200,'duplicate source')
    proof['prompts']=len(mains)
    proof['changes']=sum(e['clarified'] for e in mains)
    proof['composition']=dict(Counter(e['stratum'] for e in mains))
    proof['probes']=len(entries)-len(mains)
    cfg['sources']=sorted({relative(f) for f in source_paths+RESEARCH})
    print(proj,proof,flush=True)
    return cfg,entries,measures,proof


def verify_witnesses(cfg,entries,measures,proof):
    proj=cfg['project']
    primary=Path('evidence')/('witness-'+proj+'-bridge1')
    probes=Path('evidence')/('probe-scope-'+proj+'-one')
    w,p=(load(d/'summary.json') for d in (primary,probes))
    start=load(primary/'start.json')['inputs']
    registered=Path('private/preflight')/proj/'all1'
    check(start['signals']==filehash(registered/'measurements.jsonl') and
          start['enrollment']==filehash(registered/'entries.jsonl') and
          start['program']==filehash('analysis/witness.py') and start['actions']==filehash('field/actions.py'),
          'changed witness')
    check(w['cases']==w['prepared']==w['representable']==200 and w['expected']==w['attempts']==600 and
          not any((w['problems'],w['unmatched'],w['not_representable'])),'reference or scope mismatch')
    check(p['attempts']==p['passed']==80 and p['probes']==40 and p['smoke']==5 and
          p['source']==filehash(probes/'scope.jsonl'),'incomplete probe witnesses')
    sig=load(probes/'start.json')['inputs']
    check(sig['inputs']==inventory(registered) and sig['engine']==inventory('field') and
          sig['script']==filehash('analysis/probe_scope.py'),'engine drift')
    all_scope=rows(primary/'scope.jsonl')
    check(len(all_scope)==200 and all(r['scope_ok'] for r in all_scope),'patches exceed scope')
    confirmed=[]
    for e,m in zip(entries,measures,strict=True):
        check((e['key'],e['step'],e['slot'])==(m['key'],m['step'],m['slot']),'eligibility coordinates')
        if e['slot']: continue
        scope=all_scope[e['step']-1]
        check(scope['id']==e['key'] and scope['visible']==m['visible'],'scope drift')
        for label in ('parent','reference','wrong'):
            f=primary/(f"{e['step']:03d}-"+label+'.json')
            r=load(f)
            tr=r['trial']
            check((tr['id'],tr['step'],tr['variant'],tr['judge'])==(e['key'],e['step'],label,m['judge']),
                  'witness mismatch')
            check(r['ok'] is True and r['assessment']['success']==int(label=='reference'),'bad witness')
            confirmed.append(tr)
    check(w['trials']==digest(confirmed),'witness digest')
    proof['replay']=dict(project=proj,passed=w['expected'],tested=w['attempts'],probe_controls=p['passed'],
                probe_smoke=p['smoke'],max_changes=max(x['lines'] for x in all_scope),
                max_files=max(x['files'] for x in all_scope),max_probe_changes=p['max_lines'])
    for directory in (primary,probes):
        cfg['sources'].extend(relative(directory/k) for k in inventory(directory))
    cfg['sources']=sorted(set(cfg['sources']))


def main(proj,approve,audit):
    cfg,entries,measures,proof=initial(proj)
    if audit:return
    verify_witnesses(cfg,entries,measures,proof)
    print('witnesses',proof['replay'])
    if approve:
        dest=Path('private')/('locked-'+cfg['run'])
        check(not dest.exists(),'case already assigned')
        proof['lock_ms']=ms()
        cfg.update(approved=True,formal=False,api=False,evidence=proof)
        cfg['missing']=(['quota: revised 19 < 20; not a field family'] if proj=='p05' else [])
        cfg['sources_count']=len(cfg['sources'])
        cfg['input_fingerprint']=digest(plan.choose_sources(cfg))
        durable(dest/'entries.jsonl',emit(entries))
        save(dest/'gate.json',cfg)
        save('journal/admit-'+cfg['run']+'.json',dict(ms=ms(),source=inventory(dest),
             project=proj,scope=cfg['scope'],approved=True,formal=False,checks=proof))
        print(cfg['run'],'locked',filehash(dest/'gate.json'))


if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('project',choices=list(PROJECTS))
    g=a.add_mutually_exclusive_group()
    g.add_argument('--approve',action='store_true')
    g.add_argument('--preflight-only',action='store_true')
    opt=a.parse_args()
    main(opt.project,opt.approve,opt.preflight_only)
