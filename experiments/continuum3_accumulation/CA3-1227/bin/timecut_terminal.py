"""Вторая остановка до раскрытия. Сохраняет журнал, ни одной новой выдачи."""
import argparse
import datetime as dt
from pathlib import Path
import shutil
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'bin'),str(ROOT/'analysis')]
from administrative import SECOND
from facts import check,load,filehash,data,rows
import status
import terminal_window as window


def capture(confirmed):
    check(ROOT==Path.cwd() and sys.flags.isolated and sys.flags.dont_write_bytecode,'isolated original lab only')
    target=ROOT/'journal/terminal-cut.json'
    dest=ROOT/'work/terminal-stop-hist02'
    check(not dest.exists() and not target.exists(),'already captured')
    gate=load(ROOT/'journal/terminal-rule.json')
    for k,h in gate['frozen_files'].items():check(filehash(ROOT/k)==h,k)
    first=ROOT/'journal/schedule-cut.json'
    before=load(first)
    state=status.report('hist02',ROOT)
    check(state['action'] in ('closed','planned_not_authorized_by_this_check') and
          not state['current_wave_exceptions'] and state['authoritative_tip']['head']==state['head'] and
          set(state['states'])<=set(('planned','sealed')) and state['hash_plan']==before['plan_sha256'] and
          state['anchored_assignments']==state['states']['sealed'],'not cleanly stopped')
    wave=state['sealed_anchor']
    check(wave>=before['wave'] and (before['allowed'] or wave==before['wave']),'unexpected reserve use')
    live=ROOT/'raw/hist02'
    hashes=status.captures(live)
    hashes['sealed.jsonl']=filehash(live/'sealed.jsonl')
    sealed=(live/'sealed.jsonl').read_bytes()
    prefix=(ROOT/'work/initial-stop-hist02/sealed.jsonl').read_bytes()
    check(sealed.startswith(prefix) and len(sealed.splitlines())==state['anchored_assignments'],'preserve prefix')
    dest.mkdir()
    for name,h in hashes.items():
        shutil.copyfile(live/name,dest/name)
        check(filehash(dest/name)==h==filehash(live/name),'changed while copying')
    at=int(time.time())
    stamp=dict(run='hist02',at_unix=at,utc=dt.datetime.fromtimestamp(at,dt.timezone.utc).isoformat(),
      prior_stop=SECOND,end=window.END,wave=wave,sealed=state['anchored_assignments'],
      anchor=state['authoritative_tip'],files=hashes,free_bytes=shutil.disk_usage(ROOT).free,
      resource_ready=confirmed,plan_sha256=state['hash_plan'],first_cut_sha256=filehash(first),issues_by_check=0)
    stamp['allowed']=window.eligible(before,stamp)
    if stamp['allowed']:
        pending=window.verify_remaining(rows(ROOT/'reg/hist02/plan.jsonl'),wave)
        check(len(pending)==state['states']['planned'],'not only planned probes')
        check(all(not (live/'packets'/p['id'][:20]).exists() for p in pending),'previous packet')
    with target.open('xb') as f:f.write(data(stamp)+b'\n')
    print(wave,stamp['sealed'],stamp['allowed'],filehash(target))


if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('--previous-process-finished',action='store_true',required=True)
    a.add_argument('--reserve-ready',action='store_true',help='только остановка по времени, ресурсы проверены')
    capture(a.parse_args().reserve_ready)
