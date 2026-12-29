"""Жёсткая граница прежнего окна. Только исходные новые пробы на уже закрытом S200."""
from facts import check,filehash,load,rows,sha
import administrative

END=1798470600
MINIMUM=232
DISK=20*1024**3


def eligible(first,second):
    now=second['at_unix']
    return bool(first['allowed'] and second['resource_ready'] and second['free_bytes']>=DISK and
                first['wave']<second['wave'] and MINIMUM<=second['wave']<240 and
                administrative.SECOND<=now+administrative.MARGIN<END)


def verify_remaining(order,barrier):
    todo=[p for p in order if p['wave']>barrier]
    check(MINIMUM<=barrier<240 and len(todo)==6*(240-barrier) and
          all(v['step']==200 and 1<=v['slot']<=8 and v['role']=='probe' for v in todo),
          'no extension of main trajectories')
    return todo


def verify_times(first,receipt,observations):
    split=receipt['wave']
    late=[o for o in observations if o['wave']>split]
    in_time=[o for o in observations if o['wave']<=split]
    check(split>=first['wave'] and receipt['allowed']==eligible(first,receipt),'unexpected late window')
    check(receipt['at_unix']>=first['at_unix'] and receipt['end']==END and
          receipt['issues_by_check']==0 and receipt['prior_stop']==administrative.SECOND,'administrative receipt')
    check(len(in_time)==receipt['sealed'] and max(v['wave'] for v in in_time)==split,
          'preserved order')
    # A decision is taken before capacity and preparation. Check actual start separately.
    check(all(v['started_ms']<administrative.SECOND*1000 for v in in_time),'late observation marked original')
    check(not late or receipt['allowed'] and all(
          max(receipt['at_unix'],administrative.SECOND)*1000<=v['started_ms']<END*1000
          and v['role']=='probe' and v['step']==200 for v in late),'late cutoff')
    return in_time,late


def measured(root,obs):
    original=administrative.measure(root,obs)
    initial=load(root/'journal/schedule-cut.json')
    receipt=load(root/'journal/terminal-cut.json')
    check(receipt['anchor']==load(root/'journal'/('hist02-%03d.json'%receipt['wave'])) and
          receipt['plan_sha256']==initial['plan_sha256'] and
          receipt['first_cut_sha256']==original['receipt'],'terminal cut linkage')
    in_time,late=verify_times(initial,receipt,obs)
    if receipt['allowed']:
        pending=verify_remaining(rows(root/'reg/hist02/plan.jsonl'),receipt['wave'])
        check([p['id'] for p in pending][:len(late)]==[p['id'] for p in late],'not the same tail')
    stream=(root/'export/hist02/sealed.jsonl').read_bytes().splitlines(keepends=True)
    check(sha(b''.join(stream[:len(in_time)]))==receipt['files']['sealed.jsonl'],'second prefix changed')
    return dict(**original,by_deadline=administrative.slice_at(in_time),late_assignments=len(late),
                late_waves=sorted({v['wave'] for v in late}),supplement_end=END,eligible_late=receipt['allowed'],
                second_sha256=receipt['files']['sealed.jsonl'],second_cut=filehash(root/'journal/terminal-cut.json'))


def local(root,lab):
    receipt=load(root/'journal/terminal-cut.json')
    area=lab/'work/terminal-stop-hist02'
    for k,h in receipt['files'].items():
        f=area/k
        check(f.resolve()==f and f.parent==area and filehash(f)==h,'preserved second snapshot drift')
    return len(receipt['files'])
