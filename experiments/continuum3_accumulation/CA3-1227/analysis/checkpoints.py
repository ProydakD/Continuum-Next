"""Независимая от результатов карта барьеров, питания профилей и точки продолжения."""
from collections import Counter
import datetime as dt
import itertools
from facts import check, digest, filehash, load, rows, uniq


def utc(stamp):
    if stamp is None:return None
    return dt.datetime.fromtimestamp(stamp/1000,dt.timezone.utc).isoformat(timespec='milliseconds')


def waves(root,run,records):
    entries=rows(root/'reg'/run/'plan.jsonl')
    primary=uniq(rows(root/'export'/run/'primary.jsonl'))
    pending=uniq(rows(root/'export'/run/'pending.jsonl'))
    fact=uniq(records)
    journal=rows(root/'export'/run/'log.jsonl')
    last=load(root/'journal'/f'{run}-000.json')
    check(last==dict(events=len(entries),head=journal[len(entries)-1]['head']),'initial plan anchor')
    actual={x['id']:x['state'] for x in journal}
    all_done=0
    result=[]
    previous_end=None
    for wave,block in itertools.groupby(entries,key=lambda r:r['wave']):
        chunk=list(block)
        first=chunk[0]
        ids=[t['id'] for t in chunk]
        anchored=(root/'journal'/f'{run}-{wave:03}.json')
        done=[fact[x] for x in ids if x in fact]
        sealed=len(done)
        check(all((r['snapshot'],r['task'],r['judge'])==(first['snapshot'],first['task'],first['judge'])
                  for r in chunk),'not common input')
        status=Counter(actual[x] for x in ids)
        check(status['sealed']==sealed and len(ids)-sealed==sum(k in pending for k in ids),'barrier accounting')
        start=min((r['started_ms'] for r in done),default=None)
        end=max((r['ended_ms'] for r in done),default=None)
        gap=None if previous_end is None or start is None else start-previous_end
        if gap is not None:check(gap>=0,'overlapping waves')
        if end is not None:previous_end=end
        anchor=None
        if anchored.exists():
            check(sealed==len(ids),'partial barrier committed')
            saved=load(anchored)
            cursor=last['events']+4*sealed
            tail=journal[last['events']:cursor]
            check(saved==dict(events=cursor,head=tail[-1]['head']) and
                  Counter(i['id'] for i in tail)==Counter({k:4 for k in ids}),'wave anchor mismatch')
            anchor=dict(path=anchored.relative_to(root).as_posix(),sha256=filehash(anchored),**saved)
            last=saved
        else:
            check(not sealed or sealed<len(ids),'missing barrier')
        individual=[]
        for t in chunk:
            rid=t['id']
            meta=dict(id=rid,arm=t['arm'],parent=t['parent'],state=actual[rid],role=t['role'])
            if rid in fact:
                p=primary[rid]
                meta.update(source=p['physical_before'],target=p['physical_after'],size=p['profile_bytes'],
                            logical_source=p['logical_before'],logical_target=p['logical_after'],
                            persist=bool(t['arm']!='A' and t['slot']==0),session=p['session'])
            individual.append(meta)
        amounts=[r['recorded']['shadow'] for r in done]
        all_done+=sealed
        result.append(dict(run=run,wave=wave,step=first['step'],slot=first['slot'],snapshot=first['snapshot'],
                     order=[x['arm'] for x in chunk],input_sha=digest(chunk),count=len(ids),status=status,
                     closed_total=all_done,start_utc=utc(start),end_utc=utc(end),
                     span_ms=end-start if done else None,gap_before_ms=gap,
                     participant_ms=sum(r['elapsed'] for r in done) if done else None,
                     service_ms=sum(r['mem_ms'] for r in done) if done else None,
                     shadow_units_lower=sum(x for x in amounts if x is not None) if done else None,
                     missing_amounts=amounts.count(None),anchor=anchor,profiles=individual))
    check(all_done==len(fact)==len(primary),'dropped ledger entries')
    return result


def resume_point(run,entries):
    anchored=[w for w in entries if w['anchor']]
    safe=next((x for x in entries if not x['anchor']),None)
    uncertain=[q['id'] for e in entries if not e['anchor'] for q in e['profiles']
               if q['state']!='planned']
    return dict(run=run,assigned_plan=sum(w['count'] for w in entries),
                closed=sum(w['status'].get('sealed',0) for w in entries),
                last_anchored_wave=anchored[-1]['wave'] if anchored else 0,
                last_anchor=anchored[-1]['anchor'] if anchored else None,
                remaining_waves=len(entries)-len(anchored),
                next_barrier={k:safe[k] for k in ('wave','step','slot','status')} if safe else None,
                manual_reconciliation=uncertain,
                state='quarantine' if uncertain else 'complete' if not safe else 'paused',
                warning='Status at close only. Check current ledger after the scheduler stops. Never reissue without reconciliation.')
