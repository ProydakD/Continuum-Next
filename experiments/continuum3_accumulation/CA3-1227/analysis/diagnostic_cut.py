"""Две границы отдельной диагностической цепочки; не использует результат для допуска."""
from collections import Counter
import datetime as dt
from pathlib import Path
import shutil
import sys
import time
from facts import check,data,filehash,load,rows,sha
from administrative import slice_at
from time_membership import membership

FIRST=1798510018
STOP=1798553224
MARGIN=425
DISK=20*1024**3
LABEL='diagnostic-cut-hist05'
TAG='journal/diagnostic-cut.json'
POLICY='journal/diagnostic-cut-rule.json'


def eligible(stamp):
    now=stamp['at_unix']
    return bool(0<stamp['wave']<240 and FIRST<=now+MARGIN<STOP and stamp['reason']=='time' and
                stamp['resource_ready'] and stamp['free_bytes']>=DISK)


def verified(plan,stamp,stream):
    check(stamp['run']=='hist05' and stamp['reason'] in ('completed','time','resource') and
          (stamp['reason']=='completed')==(stamp['wave']==240) and 0<stamp['wave']<=240 and
          stamp['initial_stop']==FIRST and stamp['new_stop']==STOP and stamp['margin']==MARGIN and
          stamp['allowed']==eligible(stamp) and stamp['issues_by_check']==0 and
          stamp['not_started']==len(plan)-stamp['sealed'],'wrong window')
    check(stamp['anchor']['events']==len(plan)+stamp['sealed']*4,'wrong chain length')
    check(stamp['utc']==dt.datetime.fromtimestamp(stamp['at_unix'],dt.timezone.utc).isoformat(),'date drift')
    counts=membership(plan,stream,stamp,'diagnostic')
    counts.pop('prefix165_sha256')
    return counts


def classify(plan,obs,stamp):
    n=stamp['sealed']
    check(n<=len(obs)<=len(plan) and len(obs)==sum(x['wave']<=obs[-1]['wave'] for x in plan),'partial barrier')
    check(all(all(p[k]==o[k]for k in ('id','wave','step','slot','role','arm'))for p,o in zip(plan,obs)),
          'diagnostic order changed')
    prior,additional=obs[:n],obs[n:]
    check(all(r['wave']<=stamp['wave'] and r['started_ms']<FIRST*1000 for r in prior),'old budget crossed')
    if additional:
        check(stamp['allowed'] and eligible(stamp) and
              all(r['wave']>stamp['wave'] and max(stamp['at_unix'],FIRST)*1000<=r['started_ms']<STOP*1000
                  for r in additional),'unexpected continuation')
    return prior,additional


def report(root,obs):
    stamp=load(root/TAG)
    order=root/'reg/hist05/plan.jsonl'
    check(stamp['policy']==filehash(root/POLICY) and stamp['plan_sha256']==filehash(order) and
          stamp['anchor']==load(root/'journal'/f"hist05-{stamp['wave']:03}.json"),'unverified provenance')
    plan=rows(order)
    sealed=(root/'export/hist05/sealed.jsonl').read_bytes()
    check(len(sealed.splitlines())==len(obs),'stream size')
    counts=verified(plan,stamp,sealed)
    prior,additional=classify(plan,obs,stamp)
    return dict(stop=stamp,prior=slice_at(prior),observed=slice_at(obs),counts=counts,added=len(additional),
                added_roles=Counter(x['role']for x in additional),added_ids=[r['id']for r in additional],
                added_waves=sorted({x['wave']for x in additional}),diagnostic_only=True,
                first_extra_ms=min((x['started_ms']for x in additional),default=None))


def local(root,lab):
    stamp=load(root/TAG)
    for k,h in stamp['files'].items():
        p=lab/'work'/LABEL/k
        check(p.parent==lab/'work'/LABEL and p.resolve()==p and filehash(p)==h,'changed old budget')
    return len(stamp['files'])


def capture(root,reason,resource_ready):
    check(sys.flags.isolated and sys.flags.dont_write_bytecode and
          root==Path.cwd().resolve()==Path(__file__).resolve().parents[1],'original isolated lab only')
    sys.path.insert(0,str(root/'bin'))
    import status
    target=root/TAG
    dest=root/'work'/LABEL
    check(not dest.exists() and not target.exists() and not(root/'journal/hist05-closed.json').exists(),
          'already captured or open')
    for name,h in load(root/POLICY)['frozen_files'].items():
        check(filehash(root/name)==h,'policy changed: '+name)
    state=status.report('hist05',root)
    check(state['action'] in ('closed','planned_not_authorized_by_this_check') and
          not state['current_wave_exceptions'] and state['authoritative_tip']['head']==state['head'] and
          set(state['states'])<={'planned','sealed'} and state['issued_by_check']==0 and
          state['anchored_assignments']==state['states']['sealed'],'not cleanly stopped')
    wave=state['sealed_anchor']
    order=root/'reg/hist05/plan.jsonl'
    plan=rows(order)
    source=root/'raw/hist05'
    todo=[p for p in plan if p['wave']>wave]
    check(len(todo)==state['states'].get('planned',0) and
          all(not (source/'packets'/p['id'][:20]).exists() for p in todo),'earlier issuance')
    hashes=status.captures(source)
    hashes.update({'sealed.jsonl':filehash(source/'sealed.jsonl'),'plan.jsonl':filehash(order)})
    at=int(time.time())
    stamp=dict(run='hist05',at_unix=at,utc=dt.datetime.fromtimestamp(at,dt.timezone.utc).isoformat(),
               wave=wave,sealed=state['anchored_assignments'],anchor=state['authoritative_tip'],files=hashes,
               plan_sha256=state['hash_plan'],policy=filehash(root/POLICY),free_bytes=shutil.disk_usage(root).free,
               reason=reason,resource_ready=resource_ready,not_started=len(todo),issues_by_check=0,
               initial_stop=FIRST,new_stop=STOP,margin=MARGIN)
    check(reason!='time'or at+MARGIN>=FIRST,'not a time stop')
    stamp['allowed']=eligible(stamp)
    verified(plan,stamp,(source/'sealed.jsonl').read_bytes())
    dest.mkdir()
    for name,h in hashes.items():
        p=order if name=='plan.jsonl'else source/name
        shutil.copyfile(p,dest/name)
        check(filehash(dest/name)==h==filehash(p),'source moved')
    with target.open('xb')as f:f.write(data(stamp)+b'\n')
    print(wave,stamp['sealed'],stamp['allowed'],FIRST,STOP,filehash(target))
