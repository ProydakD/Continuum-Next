"""Предыдущий бюджет завершён. Сохранить третий срез без единой выдачи."""
import argparse
import datetime as dt
from pathlib import Path
import shutil
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'bin'),str(ROOT/'analysis')]
import status
import owner_window as owner
import time_membership as membership
from facts import check,data,filehash,load,rows


def capture(confirmed):
    check(ROOT==Path.cwd().resolve() and sys.flags.isolated and sys.flags.dont_write_bytecode,
          'original isolated laboratory only')
    target=ROOT/'journal/owner-cut.json'
    dest=ROOT/'work'/owner.LABEL
    check(not dest.exists() and not target.exists(),'already captured')
    policy=ROOT/'journal/owner-time-ready.json'
    for k,h in load(policy)['frozen_files'].items():
        check(filehash(ROOT/k)==h,k)
    a=ROOT/'journal/schedule-cut.json'
    b=ROOT/'journal/terminal-cut.json'
    first,second=map(load,(a,b))
    membership.local(ROOT)
    state=status.report('hist02',ROOT)
    check(state['action'] in ('closed','planned_not_authorized_by_this_check') and
          not state['current_wave_exceptions'] and state['authoritative_tip']['head']==state['head'] and
          set(state['states'])<=set(('planned','sealed')) and state['hash_plan']==second['plan_sha256'] and
          state['anchored_assignments']==state['states']['sealed'],'not cleanly stopped')
    wave=state['sealed_anchor']
    check(wave>=second['wave'] and (second['allowed'] or wave==second['wave']),'incorrect previous budget')
    plan=rows(ROOT/'reg/hist02/plan.jsonl')
    root=ROOT/'raw/hist02'
    hashes=status.captures(root)
    hashes['sealed.jsonl']=filehash(root/'sealed.jsonl')
    before=(ROOT/'work'/membership.SECOND/'sealed.jsonl').read_bytes()
    sealed=(root/'sealed.jsonl').read_bytes()
    check(sealed.startswith(before) and len(sealed.splitlines())==state['anchored_assignments'],'preserve prefix')
    todo=[p for p in plan if p['wave']>wave]
    check(len(todo)==state['states'].get('planned',0) and
          all(not (root/'packets'/p['id'][:20]).exists() for p in todo),'earlier issuance')
    at=int(time.time())
    stamp=dict(run='hist02',at_unix=at,utc=dt.datetime.fromtimestamp(at,dt.timezone.utc).isoformat(),
      wave=wave,sealed=state['anchored_assignments'],anchor=state['authoritative_tip'],files=hashes,
      free_bytes=shutil.disk_usage(ROOT).free,resource_ready=confirmed,plan_sha256=state['hash_plan'],
      first=filehash(a),second=filehash(b),policy=filehash(policy),issues_by_check=0,
      not_before=owner.not_before(second),end=owner.END)
    stamp['allowed']=owner.possible(first,second,stamp)
    membership.membership(plan,sealed,stamp,'third')
    dest.mkdir()
    for name,h in hashes.items():
        shutil.copyfile(root/name,dest/name)
        check(filehash(dest/name)==h==filehash(root/name),'changed while copying')
    with target.open('xb') as f:f.write(data(stamp)+b'\n')
    print(wave,stamp['sealed'],stamp['allowed'],stamp['not_before'],stamp['end'],filehash(target))


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('--previous-budget-closed',action='store_true',required=True)
    a.add_argument('--resource-ready',action='store_true',help='только остановка по времени и подтверждённый запас')
    capture(a.parse_args().resource_ready)
