"""Регистрация независимой исторической серии. Секретная карта отдельно от команды участника."""
import argparse
from collections import Counter
import datetime as dt
import importlib
from pathlib import Path
import re
import shutil
import sys

from actions import validate_blobs
from common import BASELINE, SEED, POINTS, check, data, digest, durable, emit, filehash, inventory, load, rows, save, sha
from ledger import Ledger
from transport import CONFIG
import study

ENGINE=Path(__file__).resolve().parent
LAB=Path.cwd().resolve()
PUB=('project','step','slot','stratum','task','snapshot','judge')
EXTRA=['kit/SHA256SUMS','kit/scripts/study.py','reg/registration.md','reg/rates.json','reg/versions.json',
       'reg/correction-01.md','roles/method/scenarios.json','roles/method/METHOD.ru.md','roles/method/power.json',
       'roles/continuum/probe.report.json','roles/runner/recovery.synthetic.json','roles/corpus/protocol.json',
       'reg/field-bridge.md','reg/historical.md','reg/calibration.md']
MODS={}
KEYMAP={}


def import_project(project):
    check(re.fullmatch(r'[pr][0-9]{2}',project),'invalid project')
    for kind in ('bridge','probes'):
        root=LAB/'roles'/f'{kind}_{project}'
        if not (root/(kind+'.py')).exists():
            check(kind=='probes','missing input provider')
            continue
        sys.path.insert(0,str(root))
        module=importlib.import_module(kind)
        check(Path(module.__file__).resolve()==root/(kind+'.py'),'wrong module')
        MODS[kind]=module


def provider(entry):
    return MODS['probes' if entry['slot'] else 'bridge']


def metadata(entry):
    mod=provider(entry)
    key=entry['key']
    report=mod.describe(key)
    check(report['pre_rev']==entry['pre_rev'] and report['next_rev']==entry['next_rev'],'unexpected revision')
    if 'prompt' in entry:
        check(not entry['slot'],'probe override')
        check(sha(report['task'].encode())==entry['base_prompt'],'unexpected wording')
        report['task']=entry['prompt']
    check(all(isinstance(report[k],str) and report[k].strip() for k in
              ('task','environment','hints','origin','license','judge','pre_rev','next_rev')),'incomplete card')
    check(study.hashed(report['judge']) and all(c.isprintable() or c in '\t\n\r' for c in report['task']),
          'invalid card bytes')
    check('{{TOOLS_AND_WORKSPACE}}' not in report['task'] and '{{VISIBLE_TASK}}' not in report['task'],'template')
    files=mod.visible(key)
    allowed=sorted(report['allowed'])
    vis=validate_blobs(files,allowed)
    # Не включая ключ, ссылки на будущую правку и содержимое проверки.
    snapshot=digest(dict(environment=report['environment'],pre_rev=entry['pre_rev'],
                         hints=report['hints'],files=vis,allowed=allowed))
    meta=dict(visible=vis,snapshot=snapshot,task=sha(report['task'].encode()),judge=report['judge'],
              card_hash=digest(report),entry_hash=digest(entry))
    return meta,files,report


def read_card(step,slot):
    entry,frozen=KEYMAP[(step,slot)]
    meta,files,report=metadata(entry)
    check(frozen==meta,'card drift')
    return meta,files,report,entry


def choose_sources(config):
    project=config['project']
    paths=EXTRA+config['sources']
    for role in ('bridge','field','probes'):
        directory=LAB/'roles'/f'{role}_{project}'
        for path in directory.rglob('*'):
            if path.suffix in ('.py','.js','.cjs','.mjs'):
                paths.append(path.relative_to(LAB).as_posix())
    out={}
    for rel in sorted(set(paths)):
        p=LAB/rel
        check(p.resolve().is_relative_to(LAB) and not p.is_symlink() and p.is_file(),'unregistered source')
        out[rel]=filehash(p)
    return out


def check_entries(entries,config):
    horizon=config['horizon']
    check(horizon in POINTS,'invalid horizon')
    check(config['scope'] in ('individual_case','diagnostic','open_calibration'),'not a campaign')
    check(config['missing'] or horizon==200,'unexplained truncation')
    check(config['probes']==sorted(set(config['probes'])) and
          set(config['probes'])<={k for k in POINTS if k<=horizon},'invalid points')
    check(config['missing'] or config['probes']==list(POINTS),'missing probes')
    check([(e['step'],e['slot']) for e in entries]==[(k,i) for k in range(1,horizon+1)
              for i in range(9 if k in config['probes'] else 1)],'missing entries or order')
    check(len({(bool(e['slot']),e['key']) for e in entries})==len(entries),'reused field key')
    check(all(e['stratum'] in study.STRATA and study.hashed(e['proof']) for e in entries),'missing classification/proof')
    for k in config['probes']:
        block=[e for e in entries if e['step']==k and e['slot']]
        check(Counter(e['stratum'] for e in block)=={s:2 for s in study.STRATA},'imbalanced probe block')
        for e in block:
            ancestors=e['ancestors']
            if e['stratum']=='novel':
                check(not ancestors,'novel dependency')
            else:
                check(ancestors and all(type(t)==int and 1<=t<k for t in ancestors),'probe dependency')
                check(k==10 or k-min(ancestors)>10,'short probe lag')
    if config['scope']=='individual_case':
        c=Counter(e['stratum'] for e in entries if not e['slot'])
        check(horizon==200 and len(config['probes'])==5 and 50<=c['novel']<=100 and 40<=c['reuse']<=100 and
              20<=c['revised']<=60 and 20<=c['unrelated']<=60,'individual admission gate')


def verify_cases(config,entries,metas):
    project=config['project']
    check_entries(entries,config)
    cases=[dict(project=project,**{k:e[k] for k in ('step','slot','stratum')},
                **{k:m[k] for k in ('task','snapshot','judge')})
           for e,m in zip(entries,metas,strict=True)]
    check(len(set(c['task'] for c in cases))==len(cases),'duplicate requirement')
    main={c['step']:c['snapshot'] for c in cases if not c['slot']}
    check(len(set(main.values()))==len(main),'duplicate starting point')
    for k in config['probes']:
        snapshots={c['snapshot'] for c in cases if c['step']==k and c['slot']}
        check(len(snapshots)==1,'different snapshots at same checkpoint')
        s=snapshots.pop()
        check((s==main.get(k+1) if k<config['horizon'] else s not in main.values()),'wrong S(k)')
    return cases


def schedule(design,cases):
    study.design_ok(design)
    check(design['stage']=='dev' and design['cases_sha256']==sha(emit(cases)),'tampered design')
    if len(cases)==240:
        return study.schedule(design,cases)
    # Отдельная открытая диагностика: незаполненные блоки не превращаются в задачи.
    salt=digest(design)
    parents={}
    plan=[]
    for wave,case in enumerate(cases,1):
        k,slot,project=(case[a] for a in ('step','slot','project'))
        if not slot and k in (16,41,91,191): parents.pop('D10',None)
        arms=list('ABCD')
        if slot: arms.extend(('D0','D10'))
        elif any(end-9<=k<=end for end in POINTS[1:] if end in design['observed_points']):
            arms.append('D10')
        order=sorted(arms,key=lambda a:digest([design['seed'],project,k,slot,a]))
        for pos,arm in enumerate(order,1):
            role='probe' if slot else ('rebuild' if arm=='D10' else 'main')
            parent=parents.get('D' if slot and k==10 and arm=='D10' else arm)
            attrs=dict(**case,arm=arm,role=role,wave=wave,position=pos,parent=parent,freeze=salt)
            rid=digest(attrs)
            plan.append(dict(**attrs,id=rid))
            if not slot and arm!='A':parents[arm]=rid
    return plan


def materialize(config,entries,meta_out):
    check_entries(entries,config)
    import_project(config['project'])
    result=[]
    for i,entry in enumerate(entries,1):
        meta=metadata(entry)[0]
        if i%10==0:print('inputs verified',i,flush=True)
        result.append(meta)
    cases=verify_cases(config,entries,result)
    durable(meta_out,emit(result))
    return cases


def freeze(run):
    dest=LAB/'reg'/run
    hidden=LAB/'private'/('locked-'+run)
    root=LAB/'raw'/run
    check(not dest.exists() and not root.exists(),'run already exists')
    config=load(hidden/'gate.json')
    entries=rows(hidden/'entries.jsonl')
    check(config['run']==run and config['approved'] is True,'unapproved gate')
    inputs=choose_sources(config)
    meta_out=hidden/'metadata.jsonl'
    cases=materialize(config,entries,meta_out)
    check(inputs==choose_sources(config),'changed inputs during preparation')
    dest.mkdir()
    engine=dest/'engine'
    engine.mkdir()
    for name in ('actions.py','common.py','controls.py','dmemory.py','ledger.py','transport.py',
                 'plan.py','dispatch.py','worker.py','cost.py','study.py'):
        shutil.copyfile(ENGINE/name,engine/name)
    for name in ('handoff.md','READER.txt'):
        shutil.copyfile(LAB/'kit'/'templates'/name,engine/name)
    protocol={'code':inventory(engine),'inputs':inputs,'local':inventory(hidden)}
    save(dest/'protocol.json',protocol)
    design=dict(stage='dev',mode='historical',run=run,baseline=BASELINE,seed=SEED,projects=[config['project']],
                model=CONFIG['model'],effort=CONFIG['reasoning_effort'],fork_turns='none',scope=config['scope'],
                checkpoints=list(POINTS),probe_slots=8,cost_basis='shadow-v1-full-cost-unavailable',
                observed_points=config['probes'],missing=config['missing'],horizon=config['horizon'],
                cases_sha256=sha(emit(cases)),protocol_sha256=filehash(dest/'protocol.json'))
    plan=schedule(design,cases)
    durable(dest/'cases.jsonl',emit(cases))
    save(dest/'design.json',design)
    durable(dest/'plan.jsonl',emit(plan))
    anchor={'utc':dt.datetime.now(dt.timezone.utc).isoformat(),'run':run,'files':inventory(dest)}
    save(LAB/'journal'/f'freeze-{run}.json',anchor)
    root.mkdir()
    (root/'checkout').mkdir()
    with Ledger(root/'ledger.sqlite',plan) as log:
        save(LAB/'journal'/f'{run}-000.json',log.anchor())
    print(run,len(plan),'freeze',filehash(LAB/'journal'/f'freeze-{run}.json'),'plan',sha(emit(plan)))


def reopen(run):
    dest=LAB/'reg'/run
    hidden=LAB/'private'/('locked-'+run)
    anchor=load(LAB/'journal'/f'freeze-{run}.json')
    check(inventory(dest)==anchor['files'] and ENGINE==dest/'engine','run the frozen engine only')
    protocol=load(dest/'protocol.json')
    check(all(filehash(LAB/p)==h for p,h in protocol['inputs'].items()),'protocol input changed')
    check(inventory(hidden)==protocol['local'],'local key changed')
    design=load(dest/'design.json')
    check(filehash(dest/'protocol.json')==design['protocol_sha256'],'protocol mismatch')
    config=load(hidden/'gate.json')
    entries=rows(hidden/'entries.jsonl')
    metas=rows(hidden/'metadata.jsonl')
    cases=verify_cases(config,entries,metas)
    plan=schedule(design,cases)
    check(emit(plan)==(dest/'plan.jsonl').read_bytes(),'altered plan')
    check(emit(cases)==(dest/'cases.jsonl').read_bytes(),'altered cases')
    import_project(config['project'])
    for e,m in zip(entries,metas,strict=True):
        check(digest(e)==m['entry_hash'],'entry mismatch')
        KEYMAP[e['step'],e['slot']]=e,m
    return design,plan


if __name__=='__main__':
    args=argparse.ArgumentParser()
    args.add_argument('run')
    opt=args.parse_args()
    check(opt.run.isalnum() and opt.run.isascii(),'unsafe run id')
    freeze(opt.run)
