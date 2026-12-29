"""Только опечатанные рубежи, или после остановки — копия исходного SQLite. Ноль выдач."""
from collections import Counter
import argparse
import json
from pathlib import Path
import shutil
import sys
import tempfile

ROOT=Path.cwd().resolve()
sys.path[:0]=[str(Path(__file__).resolve().parent),str(ROOT/'bin')]
import status


def stopped(report):
    import f_core
    from f_ledger import Ledger
    from common import check,filehash,load
    _,order=f_core.reopen('fresh02')
    snapshots=status.captures(f_core.ROOT)
    last=load(ROOT/'journal'/('fresh02-%03d.json'%report['sealed_anchor']))
    with tempfile.TemporaryDirectory(dir=ROOT/'work',prefix='status-fresh-') as name:
        for part,h in snapshots.items():
            dest=Path(name)/part
            shutil.copyfile(f_core.ROOT/part,dest)
            check(filehash(dest)==h,'changed journal')
        with Ledger(Path(name)/'ledger.sqlite',order,anchor=last,resume=True) as db:
            check(snapshots==status.captures(f_core.ROOT),'source changed')
            states=Counter(db.state(p['id']) for p in order)
            next_wave=next((p['wave'] for p in order if db.state(p['id'])!='sealed'),None)
            exceptions=[]
            for p in order:
                rid=p['id']
                state=db.state(rid)
                packet=f_core.ROOT/'packets'/rid[:20]
                if state=='sealed' or state=='planned' and not packet.exists():continue
                exceptions.append(dict(id=rid,state=state,has_response=(packet/'response.json').is_file(),
                                       has_verdict=(packet/'verdict.json').is_file()))
            if any(r['status'] in ('lost','infra','invalid') for r in db.results()) or any(
               r['state']=='planned' or r['state']=='issued' and not r['has_response'] for r in exceptions):
                action='quarantine_no_issue'
            elif exceptions or db.anchor()!=last:
                action='reconcile_offline_then_recheck'
            else:
                action='closed' if not next_wave else 'planned_not_authorized_by_this_check'
            return dict(authoritative_tip=db.anchor(),states=states,first_unsealed_wave=next_wave,
                        current_wave_exceptions=exceptions,action=action)


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('--stopped',action='store_true')
    arg=a.parse_args()
    state=status.report('fresh02')
    if arg.stopped:state.update(stopped(state))
    print(json.dumps(state,ensure_ascii=False,sort_keys=True))
