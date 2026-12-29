"""Только после завершения исходного процесса. Ничего не выдаёт и не печатает исходов."""
import argparse
import datetime as dt
from pathlib import Path
import shutil
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'bin'),str(ROOT/'analysis')]
from administrative import FIRST,SECOND,possible
from facts import check,load,filehash,data
import status


def capture(confirmed):
    check(ROOT==Path.cwd() and sys.flags.isolated and sys.flags.dont_write_bytecode,'isolated original lab only')
    target=ROOT/'journal/schedule-cut.json'
    dest=ROOT/'work/initial-stop-hist02'
    check(not dest.exists() and not target.exists(),'already captured')
    gate=load(ROOT/'journal/schedule-rule.json')
    for k,h in gate['frozen_files'].items():check(filehash(ROOT/k)==h,k)
    state=status.report('hist02',ROOT)
    check(state['action'] in ('closed','planned_not_authorized_by_this_check') and
          not state['current_wave_exceptions'] and state['authoritative_tip']['head']==state['head'] and
          set(state['states'])<=set(('planned','sealed')) and
          state['anchored_assignments']==state['states']['sealed'],'not cleanly stopped')
    wave=state['sealed_anchor']
    live=ROOT/'raw/hist02'
    hashes=status.captures(live)
    hashes['sealed.jsonl']=filehash(live/'sealed.jsonl')
    dest.mkdir()
    for name,h in hashes.items():
        shutil.copyfile(live/name,dest/name)
        check(filehash(dest/name)==h==filehash(live/name),'changed while copying')
    at=int(time.time())
    free=shutil.disk_usage(ROOT).free
    stamp=dict(run='hist02',at_unix=at,utc=dt.datetime.fromtimestamp(at,dt.timezone.utc).isoformat(),
      first_stop=FIRST,second_stop=SECOND,wave=wave,sealed=state['anchored_assignments'],
      anchor=state['authoritative_tip'],files=hashes,free_bytes=free,resource_ready=confirmed,
      allowed=possible(at,wave,confirmed,free),plan_sha256=state['hash_plan'],issues_by_check=0)
    with target.open('xb') as f:f.write(data(stamp)+b'\n')
    print(stamp['wave'],stamp['sealed'],stamp['allowed'],filehash(target))


if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('--initial-process-finished',action='store_true',required=True)
    a.add_argument('--reserve-ready',action='store_true',help='только после проверки действующей квоты и причин паузы')
    capture(a.parse_args().reserve_ready)
