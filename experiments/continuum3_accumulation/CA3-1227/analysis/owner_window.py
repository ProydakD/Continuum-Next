"""Дополнительное время владельца отдельно от исходного включения и двух старых календарных правил."""
from collections import Counter
from pathlib import Path
import tempfile

import administrative as primary
import terminal_window as terminal
import time_membership
from facts import check,filehash,load,rows,sha

END=1798488418
LABEL='owner-before-hist02'


def not_before(second):
    return terminal.END if second['allowed'] else primary.SECOND


def possible(first,second,capture):
    """Только административный недобор времени. Успех или число приёмок не являются входами."""
    wave=capture['wave']
    at=capture['at_unix']
    if (wave>=240 or at<second['at_unix'] or at+primary.MARGIN>=END or
        not all(s['resource_ready'] for s in (first,second,capture)) or
        first['free_bytes']<=10*1024**3 or min(second['free_bytes'],capture['free_bytes'])<terminal.DISK or
        not primary.FIRST<=first['at_unix']+primary.MARGIN<primary.SECOND):
        return False
    if first['allowed']!=primary.possible(first['at_unix'],first['wave'],True,first['free_bytes']):
        return False
    if second['allowed']!=terminal.eligible(first,second):
        return False
    if second['allowed']:
        return wave>second['wave'] and at+primary.MARGIN>=terminal.END
    if not wave==second['wave']<terminal.MINIMUM:
        return False
    if first['allowed']:
        return (first['wave']<wave and
                primary.SECOND<=second['at_unix']+primary.MARGIN<terminal.END)
    return wave==first['wave']<primary.MINIMUM


def verify_extension(first,second,capture,plan,obs):
    limit=not_before(second)
    check(capture['allowed']==possible(first,second,capture) and capture['not_before']==limit and
          capture['end']==END and capture['run']=='hist02' and capture['issues_by_check']==0,
          'unverified owner window')
    n=capture['sealed']
    check(n==sum(r['wave']<=capture['wave'] for r in plan) and n<=len(obs)<=len(plan) and
          second['wave']<=capture['wave']<=240 and
          (second['allowed'] or second['wave']==capture['wave']),'previously closed series mismatch')
    check(all((p['id'],p['role'],p['arm'],p['step'],p['slot'],p['wave'])==
              (r['id'],r['role'],r['arm'],r['step'],r['slot'],r['wave']) for p,r in zip(plan,obs)),
          'changed order or unexpected issue')
    older,extra=obs[:n],obs[n:]
    check(not extra or (capture['allowed'] and
                        all(max(limit,capture['at_unix'])*1000<=r['started_ms']<END*1000 for r in extra)),
          'earlier budget reused, time exceeded or no permission')
    if extra:
        check(len(obs)==sum(p['wave']<=obs[-1]['wave'] for p in plan),'unclosed additional wave')
    return older,extra


def old_budget(root,rows_before,content):
    # Дать ранее зарегистрированным программам точный префикс, не менять код или заголовки.
    source=load(root/'journal/schedule-cut.json')
    stop=load(root/'journal/terminal-cut.json')
    with tempfile.TemporaryDirectory(prefix='before-authorization-') as name:
        tmp=Path(name)
        labels={'journal/schedule-cut.json','journal/terminal-cut.json','reg/hist02/plan.jsonl'}
        labels.update(f"journal/hist02-{s['wave']:03}.json" for s in (source,stop))
        for rel in labels:
            dest=tmp/rel
            dest.parent.mkdir(parents=True,exist_ok=True)
            dest.write_bytes((root/rel).read_bytes())
        area=tmp/'export/hist02'
        area.mkdir(parents=True)
        (area/'sealed.jsonl').write_bytes(content)
        return terminal.measured(tmp,rows_before)


def measured(root,obs):
    a=root/'journal/schedule-cut.json'
    b=root/'journal/terminal-cut.json'
    c=root/'journal/owner-cut.json'
    first,second,stamp=map(load,(a,b,c))
    plan=root/'reg/hist02/plan.jsonl'
    check(stamp['first']==filehash(a) and stamp['second']==filehash(b)
          and stamp['policy']==filehash(root/'journal/owner-time-ready.json')
          and stamp['plan_sha256']==filehash(plan) and
          stamp['anchor']==load(root/'journal'/f"hist02-{stamp['wave']:03}.json"),
          'wrong administrative chain')
    original,additional=verify_extension(first,second,stamp,rows(plan),obs)
    final=(root/'export/hist02/sealed.jsonl').read_bytes().splitlines(keepends=True)
    check(len(final)==len(obs),'missing rows')
    prefix=b''.join(final[:len(original)])
    check(sha(prefix)==stamp['files']['sealed.jsonl'],'third snapshot changed')
    time_membership.membership(rows(plan),prefix,stamp,'third')
    previous=old_budget(root,original,prefix)
    new=primary.slice_at(obs)
    before=previous['observed']
    scope=dict(owner_cut=filehash(c),authorization=stamp['policy'],eligible=stamp['allowed'],
               prior=before,observed=new,added=len(additional),
               added_ids=[v['id'] for v in additional],added_roles=Counter(x['role'] for x in additional),
               added_waves=sorted({x['wave'] for x in additional}),
               first_extra_ms=min((x['started_ms'] for x in additional),default=None),
               not_before=stamp['not_before'],outer_limit=stamp['end'],old_sha256=sha(prefix),
               prior_complete=before['last']==240,extra_scope='descriptive_only')
    return previous,scope


def local(root,lab):
    receipt=load(root/'journal/owner-cut.json')
    area=lab/'work'/LABEL
    for name,value in receipt['files'].items():
        f=area/name
        check(f.resolve()==f and f.parent==area and filehash(f)==value,'preserved third snapshot drift')
    return len(receipt['files'])
