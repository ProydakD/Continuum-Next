"""Дополнительная временная сверка: ранний PR мог предшествовать squash.
Не меняет исходный протокол, не восстанавливает недостижимые Git-объекты.
"""
from collections import defaultdict, Counter
import sys
import time
from urllib.parse import urlencode
from common import PRIVATE, FAMILIES, lines, save, sha, get, utc, json
from dedup import temporal_chain, write_records
from archive import repository_condition, URL

def pr_clocks(key):
    d=PRIVATE/key
    path=d/'pr_timing.jsonl'
    meta=path.with_suffix('.meta.json')
    if not path.exists():
        repo=FAMILIES[key][0]
        sql=f"""SELECT number, toUnixTimestamp(created_at) AS created,
            toUnixTimestamp(file_time) AS file_hour, action, merge_commit_sha AS merge_sha, head_sha AS head
            FROM github_events WHERE {repository_condition(key)} AND event_type='PullRequestEvent'
            AND (action='opened' OR (action='closed' AND toUnixTimestamp(merged_at)>0))
            AND file_time >= toDateTime('2014-01-01 00:00:00','UTC')
            AND file_time < toDateTime('2025-01-01 00:00:00','UTC')
            ORDER BY number, created, file_time FORMAT JSONEachRow"""
        body=get(URL+'?'+urlencode({'user':'play','query':sql}),70_000_000)
        assert all(json.loads(r)['number']>0 for r in body.splitlines())
        save(meta,dict(utc=utc(),url=URL,anonymous_user='play',sql=sql,sha256=sha(body),rows=body.count(b'\n')))
        path.write_bytes(body)
        time.sleep(2)
    assert sha(path.read_bytes())==json.loads(meta.read_bytes())['sha256']
    opened=defaultdict(list)
    merged=defaultdict(list)
    for row in lines(path):
        if row['action']=='opened':
            opened[row['number']].append(row)
        elif row['merge_sha']:
            merged[row['merge_sha']].append(row)
    return opened,merged

def inspect(key):
    opened,merged=pr_clocks(key)
    d=PRIVATE/key
    cards=list(lines(d/'deduplicated.jsonl'))
    history=list(lines(d/'history.jsonl'))
    checks=[]
    strict=[]
    for c in cards:
        e=c['evidence']['opened']
        bound=max(e['created'],e['file_hour']+3600,e['updated'])
        assert bound<c['earliest_git_timestamp']
        prs=merged.get(c['next_rev'],[])
        numbers=sorted({p['number'] for p in prs}|set(c['evidence']['merged_prs']))
        events=[p for n in numbers for p in opened[n]]
        if not numbers:
            outcome='direct_no_pr_clock'
        elif not all(len(opened[n])==1 for n in numbers):
            outcome='missing_or_ambiguous_opening'
        elif not all(bound<p['created'] for p in events):
            outcome='hour_bound_not_before_pr'
        else:
            outcome='prior_to_git_and_pr'
            strict.append(c)
        same_head=any(p['head'] and p['head']==m['head'] and p['number']==m['number'] for p in events for m in prs)
        checks.append(dict(id=c['id'],issue_upper_bound=bound,earliest_git=c['earliest_git_timestamp'],
                prs=numbers,pr_opened=[p['created'] for p in events],same_head_observed=same_head,outcome=outcome))
    write_records(d/'pr_timing_audit.jsonl',checks)
    write_records(d/'earlier_than_pr.jsonl',strict)
    write_records(d/'earlier_than_pr_transitions.jsonl',temporal_chain(strict,history))
    out=dict(checked=len(checks),outcomes=Counter(c['outcome'] for c in checks),stronger_count=len(strict),
        identical_head_among_collisions=sum(c['outcome']=='hour_bound_not_before_pr' and c['same_head_observed'] for c in checks))
    save(d/'pr_timing.json',out)
    print(key,out,flush=True)

if __name__=='__main__':
    for key in sys.argv[1:]:
        inspect(key)
