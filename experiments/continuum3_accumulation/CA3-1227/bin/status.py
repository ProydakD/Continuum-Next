"""Без выдачи и обращений к моделям. По умолчанию не открывает даже копии БД."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
RUNS = ('cal1','ref1','dev1','hist02','hist05')


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def captures(directory):
    check(directory.resolve() == directory and directory.is_dir(), 'need original lab')
    out = {}
    for p in directory.glob('ledger.sqlite*'):
        check(p.name in ('ledger.sqlite','ledger.sqlite-wal','ledger.sqlite-shm'), 'unexpected SQLite file')
        check(p.is_file() and p.resolve()==p and p.stat().st_nlink==1, 'linked database')
        if not p.name.endswith('-shm'):
            out[p.name] = sha(p)
    check('ledger.sqlite' in out, 'missing DB')
    return out


def inspect_closed(run, directory, plan, last, expected):
    # Нельзя запускать одновременно с диспетчером. Оригинальные SQLite, WAL, SHM не открываются SQLite.
    profile = directory/'raw'/run
    frozen = directory/'reg'/run
    check(sha(directory/'journal'/('freeze-'+run+'.json')) == sha(ROOT/'journal'/('freeze-'+run+'.json')),
          'not the original lab')
    check(sha(frozen/'engine/ledger.py')==expected['engine/ledger.py'], 'wrong state machine')
    sys.path.insert(0,str(frozen/'engine'))
    from ledger import Ledger
    snapshots = captures(profile)
    scratch = directory/'work'
    check(scratch.is_dir() and scratch.resolve()==scratch,'invalid scratch area')
    with tempfile.TemporaryDirectory(dir=scratch, prefix='inspect-') as name:
        for part, checksum in snapshots.items():
            dest=Path(name)/part
            shutil.copyfile(profile/part, dest)
            check(sha(dest) == checksum, 'source moved during copy')
        with Ledger(Path(name)/'ledger.sqlite',plan,anchor=last,resume=True) as db:
            clock=db.anchor()
            pending = db.pending()
            summary = Counter(db.state(row['id']) for row in plan)
            wave = next((p['wave'] for p in plan if db.state(p['id'])!='sealed'), None)
            active = [p for p in plan if p['wave']==wave]
            alerts=[]
            for row in active:
                rid = row['id']
                packet = profile/'packets'/rid[:20]
                state = db.state(rid)
                if state=='planned' and not packet.exists():
                    continue
                alerts.append({'id':rid, 'state':state, 'has_response':(packet/'response.json').is_file(),
                               'has_verdict':(packet/'verdict.json').is_file()})
            stopped = any(row['status'] in ('lost','infra') for row in db.results())
            conflict = any(r['state']=='planned' or (r['state']=='issued' and not r['has_response']) for r in alerts)
            sealed_without_anchor = sum(1 for _ in db.results()) > (last['events']-len(plan))//4
            if stopped or conflict:
                advice = 'quarantine_no_issue'
            elif sealed_without_anchor or any(r['state'] not in ('sealed','planned') for r in alerts):
                advice = 'reconcile_offline_then_recheck'
            elif not pending:
                advice = 'closed'
            else:
                advice = 'planned_not_authorized_by_this_check'
    check(captures(profile)==snapshots,'source changed during inspection')
    return dict(authoritative_tip=clock, states=summary, first_unsealed_wave=wave,
                current_wave_exceptions=alerts, action=advice)


def report(run, directory=None):
    anchor = read(ROOT/'journal'/f'freeze-{run}.json')
    name = ROOT/'reg'/run/'plan.jsonl'
    check(sha(name)==anchor['files']['plan.jsonl'],'plan drift')
    plan = list(map(json.loads,name.read_bytes().splitlines()))
    journal = (directory or ROOT)/'journal'
    marks = sorted(journal.glob(f'{run}-[0-9][0-9][0-9].json'))
    check(marks and all(p.name == f'{run}-{i:03}.json' for i,p in enumerate(marks)), 'missing anchor')
    archived = sorted((ROOT/'journal').glob(f'{run}-[0-9][0-9][0-9].json'))
    check(len(marks)>=len(archived) and all(sha(marks[i])==sha(f) for i,f in enumerate(archived)), 'anchor mismatch')
    wave = len(marks)-1
    head = read(marks[-1])
    sealed = sum(p['wave'] <= wave for p in plan)
    check(head['events']==len(plan)+sealed*4 and wave <= plan[-1]['wave'], 'wrong anchored count')
    batch = [p for p in plan if p['wave']==wave+1]
    result = dict(run=run, sealed_anchor=wave, anchored_assignments=sealed, planned_total=len(plan),
                  head=head['head'], hash_plan=sha(name), next_if_not_yet_started=None, issued_by_check=0)
    if batch:
        result['next_if_not_yet_started'] = dict(wave=wave+1, step=batch[0]['step'], slot=batch[0]['slot'],
                                                ids=[p['id'] for p in batch])
    if directory:
        result.update(inspect_closed(run,directory,plan,head,anchor['files']))
    else:
        result['warning']='anchors only; a worker may already have been issued; not permission to start'
    return result


if __name__ == '__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('run',choices=RUNS)
    cli.add_argument('--stopped-lab',type=Path, help='только остановленная серия, путь к исходной лаборатории')
    opts=cli.parse_args()
    state=report(opts.run,opts.stopped_lab.resolve() if opts.stopped_lab else None)
    print(json.dumps(state,ensure_ascii=False,indent=2))
