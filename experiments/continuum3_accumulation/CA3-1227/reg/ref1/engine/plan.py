"""Регистрация только открытой разработки, без создания фиктивных полевых задач."""
import argparse
import datetime as dt
import shutil
import sys
from pathlib import Path

from common import BASELINE, SEED, POINTS, check, data, digest, durable, emit, filehash, inventory, load, rows, save, sha
from ledger import check_inputs, Ledger
from transport import CONFIG

ENGINE=Path(__file__).resolve().parent
LAB=Path.cwd().resolve()
PUB=('project','step','slot','stratum','task','snapshot','judge')


def card_path(mode,step,slot):
    root=LAB/'private'/'oracle'
    if mode=='dev': return root/'cases'/f'{step:03}-{slot}'
    check(mode in ('warmup','refusal'),'unregistered development mode')
    return root/'controls'/mode


def read_card(mode,step,slot):
    path=card_path(mode,step,slot)
    meta=load(path/'meta.json')
    if mode=='refusal':
        meta.update(step=1,slot=0,stratum='novel')
    check((meta['step'],meta['slot'])==(step,slot) and meta['project']=='mi','wrong assessment')
    actual=inventory(path/'visible')
    check(actual==meta['visible'],'changed inputs')
    snapshot=data({'environment':meta['environment'],'files':actual})
    check_inputs(meta,task=path/'task.txt',snapshot=snapshot,judge=path/'hidden.py')
    return meta


def cases_for(mode):
    cards=[]
    if mode=='dev':
        cases=rows(LAB/'private/oracle/cases.jsonl')
        check([(c['step'],c['slot']) for c in cases]==[(k,i) for k in range(1,26) for i in
                   range(9 if k in POINTS else 1)], 'incomplete dev')
    else:
        cases=[dict(step=1,slot=0)]
    previous=None
    for c in cases:
        k=c['step']
        meta=read_card(mode,k,c['slot'])
        row={key:meta[key] for key in PUB}
        if mode=='dev':
            check(c==row, 'card and list disagree')
            if previous is not None: check(previous==row['snapshot'],'state discontinuity')
            if not row['slot']:previous=meta['next_rev']
        cards.append((row,digest(meta)))
    return cards


def schedule(design,cases):
    check(design['stage']=='dev' and design['cases_sha256']==sha(emit(cases)), 'changed design/cases')
    salt=digest(design)
    parents={}
    plan=[]
    for wave,case in enumerate(cases,1):
        k,slot,project=(case[a] for a in ('step','slot','project'))
        if not slot and k in (16,41,91,191): parents.pop('D10',None)
        arms=list('ABCD')
        if slot: arms.extend(('D0','D10'))
        elif any(end-9<=k<=end for end in POINTS[1:]): arms.append('D10')
        order=sorted(arms,key=lambda a:digest([design['seed'],project,k,slot,a]))
        for pos,arm in enumerate(order,1):
            role='probe' if slot else ('rebuild' if arm=='D10' else 'main')
            parent=parents.get('D' if slot and k==10 and arm=='D10' else arm)
            attrs=dict(**case,arm=arm,role=role,wave=wave,position=pos,parent=parent,freeze=salt)
            rid=digest(attrs)
            plan.append(dict(**attrs,id=rid))
            if not slot and arm!='A':parents[arm]=rid
    return plan


def freeze(run,mode):
    dest=LAB/'reg'/run
    check(not dest.exists() and not (LAB/'raw'/run).exists(), 'run already exists')
    cards=cases_for(mode)
    cases=[row for row,_ in cards]
    dest.mkdir()
    engine=dest/'engine'
    engine.mkdir()
    for name in ('actions.py','box.py','common.py','controls.py','dmemory.py','ledger.py','transport.py',
                 'plan.py','dispatch.py','worker.py','cost.py'):
        shutil.copyfile(ENGINE/name,engine/name)
    for name in ('handoff.md','READER.txt'):
        shutil.copyfile(LAB/'kit'/'templates'/name,engine/name)
    extra=['kit/SHA256SUMS','reg/registration.md','reg/rates.json','reg/versions.json',
           'roles/method/scenarios.json','roles/method/METHOD.ru.md','roles/method/power.json',
           'roles/continuum/probe.report.json','roles/runner/recovery.synthetic.json']
    protocol={'code':inventory(engine),'inputs':{f:filehash(LAB/f) for f in extra},
              'card_hashes':[h for _,h in cards]}
    save(dest/'protocol.json',protocol)
    design=dict(stage='dev',mode=mode,run=run,baseline=BASELINE,seed=SEED,projects=['mi'],
                model=CONFIG['model'],effort=CONFIG['reasoning_effort'],fork_turns='none',
                checkpoints=list(POINTS),probe_slots=8,cost_basis='shadow-v1-full-cost-unavailable',
                cases_sha256=sha(emit(cases)),protocol_sha256=filehash(dest/'protocol.json'))
    plan=schedule(design,cases)
    durable(dest/'cases.jsonl',emit(cases))
    save(dest/'design.json',design)
    durable(dest/'plan.jsonl',emit(plan))
    anchor={'utc':dt.datetime.now(dt.timezone.utc).isoformat(),'run':run,'files':inventory(dest)}
    save(LAB/'journal'/f'freeze-{run}.json',anchor)
    root=LAB/'raw'/run
    root.mkdir()
    (root/'checkout').mkdir()
    with Ledger(root/'ledger.sqlite',plan) as log:
        save(LAB/'journal'/f'{run}-000.json',log.anchor())
    print(run,len(plan),'freeze',filehash(LAB/'journal'/f'freeze-{run}.json'),'plan',sha(emit(plan)))


def reopen(run):
    dest=LAB/'reg'/run
    anchor=load(LAB/'journal'/f'freeze-{run}.json')
    check(inventory(dest)==anchor['files'] and ENGINE==dest/'engine','run the frozen engine only')
    protocol=load(dest/'protocol.json')
    check(all(filehash(LAB/p)==h for p,h in protocol['inputs'].items()),'protocol input changed')
    design=load(dest/'design.json')
    check(filehash(dest/'protocol.json')==design['protocol_sha256'],'protocol mismatch')
    cards=cases_for(design['mode'])
    check([h for _,h in cards]==protocol['card_hashes'],'cards changed')
    plan=schedule(design,[c for c,_ in cards])
    check(emit(plan)==(dest/'plan.jsonl').read_bytes(),'altered plan')
    check(emit([c for c,_ in cards])==(dest/'cases.jsonl').read_bytes(),'altered cases')
    return design,plan


if __name__=='__main__':
    args=argparse.ArgumentParser()
    args.add_argument('run')
    args.add_argument('mode',choices=('dev','warmup','refusal'))
    opt=args.parse_args()
    check(opt.run.isalnum() and opt.run.isascii(),'unsafe run id')
    freeze(opt.run,opt.mode)
