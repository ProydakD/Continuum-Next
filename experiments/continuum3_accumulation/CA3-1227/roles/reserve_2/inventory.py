"""Публикация только агрегатов. Идентификаторы карточек и пересечений — в закрытом каталоге."""
from collections import Counter
import json
import sys
from common import PRIVATE, HERE, FAMILIES, RULES, lines, save, sha, utc
from dedup import write_records


def summarize(key):
    d=PRIVATE/key
    def load(stem):
        return json.loads((d/(stem+'.json')).read_bytes())
    source=load('git')
    cards=list(lines(d/'deduplicated.jsonl'))
    strict=list(lines(d/'earlier_than_pr.jsonl'))
    events=list(lines(d/'prs.jsonl'))
    strict_ids={x['id'] for x in strict}
    rejected=[r for r in lines(d/'dedup_audit.jsonl') if r['outcome']!='keep']
    overlaps=Counter()
    for r in rejected:
        if 'other' in r:
            overlaps[r['other'].split('-')[0]]+=1
    write_records(d/'withdrawals.jsonl',rejected)
    marker=Counter()
    parent_licenses={}
    for c in cards:
        for path,license in c['license_files'].items():
            rec=parent_licenses.setdefault(license['oid'],dict(path=path,sha256=license['sha256'],
                signature=license['signature'],count=0,
                url=f"https://api.github.com/repos/{source['repo']}/git/blobs/{license['oid']}"))
            rec['count']+=1
        marker[c.get('fixture_pair',c['test_signal'])]+=1
    old_merged=[p for p in events if p['action']=='closed' and p['merged'] and p['file_hour']>=1704067200]
    target=RULES['target']
    without_pairs=[c for c in cards if not c.get('fixture_pair')]
    return dict(project=key,source=source,historical_names=load('names') if key=='r11' else None,repository_metadata_url='https://api.github.com/repos/'+source['repo'],
        mining=load('mining'),screening=load('screening'),dedup=load('dedup'),pr_timing=load('pr_timing'),
        runtime_limits=load('runtime_limits'),build_hints=load('build_hints'),cross_check=load('cross_check'),overlap_by_prior_family=overlaps,
        archive_openings=load('issues.meta')['rows'],archive_pr_links=load('prs.meta')['rows'],
        merged_with_closure_2024=len(old_merged),missing_merge_sha_2024=sum(not e['merge_sha'] for e in old_merged),
        license_variants=parent_licenses,test_method=marker,
        status='static_only_pending_full_checks' if len(cards)>=target else 'insufficient_static',
        after_removing_special_fixture_signal=len(without_pairs),
        stricter_without_special_fixture_signal=sum(c['id'] in strict_ids for c in without_pairs),
        stronger_reserve=max(0,len(strict)-target),
        hashes={f:sha((d/f).read_bytes()) for f in ('deduplicated.jsonl','requirements.jsonl','transitions.jsonl',
            'earlier_than_pr.jsonl','earlier_than_pr_transitions.jsonl','withdrawals.jsonl')},
        executable_tasks_confirmed=0)


if __name__=='__main__':
    keys=sys.argv[1:]
    assert keys and keys==[k for k in FAMILIES if k in keys]
    result=[summarize(k) for k in keys]
    unused={k:v for k,v in FAMILIES.items() if k not in keys}
    report=dict(utc=utc(),assessed=result,unused=unused,field_tests=0,
                static_only=[x['project'] for x in result if x['status']=='static_only_pending_full_checks'])
    save(HERE/'inventory.json',report)
    for r in result:
        print(r['project'],r['dedup']['after_dedup'],r['pr_timing']['stronger_count'],
              r['test_method'],r['overlap_by_prior_family'],flush=True)
