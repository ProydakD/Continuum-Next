"""Независимые инварианты истории и закрытого реестра (не проверка решения или стенда)."""
import hashlib
import sys
import platform
from common import OLD, PRIOR, run
from qualify import read_blobs, license_family
from mine import CAP, CODE, EXCLUDE, WINDOW
from dedup import temporal_chain
from scope import out_of_scope
import re
import json
from common import PRIVATE, HERE, FAMILIES, RULES, git, lines, save, sha, utc
from acquire import space


def verify_registration():
    doc=json.loads((HERE/'registration.json').read_bytes())
    for name,expected in doc['source_sha256'].items():
        assert sha((HERE.parents[1]/name).read_bytes())==expected
    assert doc['limit_bytes']==8_000_000_000
    for line in (PRIOR/'SHA256SUMS').read_text('utf8').splitlines():
        checksum,name=line.split('  ',1)
        if name.endswith('.py') or name in ('protocol.json','reserve.json','private-manifest.json'):
            assert sha((PRIOR/name).read_bytes())==checksum


def first_appearance(key,tip,ancestry):
    # Независимый пересчёт: от потомков к предкам переносим минимальный индекс
    # первой родительской линии, а не запускаем обход от каждого состояния.
    positions={r['rev']:r['index'] for r in ancestry}
    result=[[2**63,0] for _ in ancestry]
    raw=git(key,'log','--topo-order','--format=%H %at %ct %P',tip)
    for line in raw.decode().splitlines():
        rev,at,ct,*parents=line.split()
        i=positions.pop(rev)
        result[i][0]=min(result[i][0],int(at),int(ct))
        result[i][1]+=1
        for parent in parents:
            positions[parent]=min(i,positions.get(parent,i))
    assert not positions and all(r[1] for r in result)
    return list(map(tuple,result))


def check_repo(key):
    source=json.loads((PRIVATE/key/'git.json').read_bytes())
    tip=source['head']
    assert git(key,'rev-parse','HEAD').decode().strip()==tip
    assert git(key,'rev-parse','--is-shallow-repository').strip()==b'false'
    assert set(git(key,'rev-list','--max-parents=0',tip).decode().splitlines())==set(source['roots'])
    git(key,'fsck','--connectivity-only','--no-reflogs','--no-dangling')
    assert source['github']['fork'] is False
    assert source['github']['full_name'].lower()==FAMILIES[key][0].lower()
    d=PRIVATE/key
    ancestry=list(lines(d/'history.jsonl'))
    direct=git(key,'log','--first-parent','--reverse','--format=%H %T %P',tip).decode().splitlines()
    assert len(ancestry)==source['default_branch_commits']==len(direct)
    for i,(r,actual) in enumerate(zip(ancestry,direct,strict=True)):
        assert r['index']==i and [r['rev'],r['tree'],*r['parents']]==actual.split()
        assert not i or r['parents'][0]==ancestry[i-1]['rev']
    mining=json.loads((d/'mining.json').read_bytes())
    assert mining['within_window']==len(ancestry)-sum(r['outcome']=='outside_window' for r in ancestry)
    assert sum(mining['rejections'].values())+mining['candidates']==mining['within_window']
    assert len(list(lines(d/'screening.jsonl')))==mining['candidates']
    pool=list(lines(d/'review_pool.jsonl'))
    decisions=list(lines(d/'dedup_audit.jsonl'))
    assert [r['id'] for r in pool]==[r['id'] for r in decisions]
    cards=list(lines(d/'deduplicated.jsonl'))
    ids=[r['id'] for r in cards]
    assert ids==[r['id'] for r in decisions if r['outcome']=='keep']
    assert ids==[r['id'] for r in lines(d/'build_hints.jsonl')]
    assert ids==[r['id'] for r in lines(d/'runtime_limits.jsonl')]
    assert list(lines(d/'withdrawals.jsonl'))==[r for r in decisions if r['outcome']!='keep']
    assert [r['id'] for r in pool]==[r['id'] for r in lines(d/'screening.jsonl') if r['outcome']=='review_pool']
    assert not any(c['independent_review'] or c['stratum'] or c['expected_behavior'] for c in cards)
    assert len(ids)==len(set(ids))
    titles=list(lines(d/'requirements.jsonl'))
    assert ids==[r['id'] for r in titles]
    assert len({r['number'] for r in titles})==len(titles)
    if key in FAMILIES:
        for ext in ['issues','prs','pr_timing','opening_titles']:
            f=d/(ext+'.jsonl')
            assert sha(f.read_bytes())==json.loads(f.with_suffix('.meta.json').read_bytes())['sha256']
        events={e['number']:e for e in lines(d/'issues.jsonl')}
        linked={(e['merge_sha'],int(i),e['number']) for e in lines(d/'prs.jsonl')
                if e['action']=='closed' and e['merged'] for i in e['refs']}
    steps=list(lines(d/'transitions.jsonl'))
    assert len(cards)==len(steps)
    last_idx=-1
    for i,(c,t,s) in enumerate(zip(cards,titles,steps,strict=True)):
        a=c['first_parent_index']
        b=cards[i+1]['first_parent_index']-1 if i+1<len(cards) else a
        assert last_idx<a<=b
        last_idx=a
        assert s['position']==i+1 and s['id']==c['id']
        assert ancestry[a-1]['rev']==c['pre_rev']==s['pre_rev']
        assert ancestry[a]['rev']==c['next_rev']==s['fix_rev']
        assert ancestry[a-1]['tree']==c['pre_tree'] and ancestry[a]['tree']==c['next_tree']
        assert [x['rev'] for x in ancestry[a+1:b+1]]==s['bridge_first_parent']
        assert ancestry[b]['rev']==s['after_rev'] and ancestry[b]['tree']==s['after_tree']
        assert c['status']=='pending_semantic_and_runtime_review'
        assert c['requirement_existed_before_solution'] is None and c['oracle_replay'] is None
        e=c['evidence']['opened']
        assert e==events[t['number']] and e['action']=='opened'
        assert sha(t['title'].encode())==e['title_sha256']==t['title_sha256']
        assert e['body_sha256']==t['body_sha256']
        assert max(e['created'],e['file_hour']+3600,e['updated'])<c['earliest_git_timestamp']
        if t['relation']=='merged_pr_closure':
            assert any((c['next_rev'],t['number'],pr) in linked for pr in t['merged_prs'])
        elif t['relation']=='issue_changelog':
            assert key=='p03' and any(p.startswith('changelog/'+str(t['number'])+'.') for p in c['other_paths'])
        else:
            assert t['relation']=='changeset_closure'
        if i in (0,len(cards)//2,len(cards)-1):
            raw=git(key,'diff','--no-ext-diff','--no-textconv','--no-renames','--full-index','--diff-algorithm=myers',
                    '--no-color','--no-indent-heuristic','-p','-U3',c['pre_rev'],c['next_rev'])
            assert sha(raw)==c['patch_sha256']
            for side,tag in [('pre_rev','pre_manifest'),('next_rev','fix_manifest')]:
                assert sha(git(key,'ls-tree','-r','-z','--full-tree',c[side]))==c[tag]['manifest_sha256']
    draft=list(lines(d/'draft200.jsonl'))
    assert len(draft)==(200 if len(cards)>=200 else 0)
    if draft:
        assert [{**s,'position':i+1} for i,s in enumerate(steps[-200:])]==draft
    assert source['github']['default_branch']==source['branch'].rsplit('/',1)[1]
    assert source['github']['license']==FAMILIES[key][1]
    bounds=first_appearance(key,tip,ancestry)
    license_oids={x['oid']:x for c in cards for x in c['license_files'].values()}
    for oid,blob in read_blobs(key,license_oids):
        assert sha(blob)==license_oids[oid]['sha256']
        assert license_family(blob)==FAMILIES[key][1]==license_oids[oid]['signature']
    for i,(c,t) in enumerate(zip(cards,titles,strict=True)):
        assert c['review_priority']==len(cards)-i
        assert c['proposal_group']==('provisional' if c['review_priority']<=RULES['target'] else 'reserve')
        assert c['changed_files']<=CAP['changed_files'] and c['changed_lines']<=CAP['changed_lines']
        assert 1<=len(c['source_paths'])<=CAP['production_files'] and c['test_lines_added']>=CAP['min_added_test_lines']
        assert CAP['min_production_lines']<=c['source_lines']<=CAP['production_lines']
        assert not set(c['source_paths'])&set(c['test_paths'])
        assert all(re.fullmatch(CODE[key],p) for p in c['source_paths'])
        assert not EXCLUDE.search(t['title']) and not out_of_scope(key,t['title'])
        assert WINDOW[0]<=c['commit_timestamp']<WINDOW[1]
        assert c['commit_timestamp']>=ancestry[c['first_parent_index']-1]['ct']
        assert bounds[c['first_parent_index']]==(c['earliest_git_timestamp'],c['newly_reachable_commits'])
    strict=list(lines(d/'earlier_than_pr.jsonl'))
    audit=list(lines(d/'pr_timing_audit.jsonl'))
    assert ids==[c['id'] for c in audit]
    assert strict==[c for c,r in zip(cards,audit,strict=True) if r['outcome']=='prior_to_git_and_pr']
    assert list(lines(d/'earlier_than_pr_transitions.jsonl'))==temporal_chain(strict,ancestry)
    opened={}
    for e in lines(d/'pr_timing.jsonl'):
        if e['action']=='opened':
            opened.setdefault(e['number'],[]).append(e['created'])
    for c,r in zip(cards,audit,strict=True):
        if r['outcome']!='prior_to_git_and_pr':
            continue
        ev=c['evidence']['opened']
        assert r['issue_upper_bound']==max(ev['created'],ev['file_hour']+3600,ev['updated'])
        assert r['prs'] and all(len(opened[n])==1 and opened[n][0]>r['issue_upper_bound'] for n in r['prs'])
        assert r['pr_opened']==[opened[n][0] for n in r['prs']]
    return dict(project=key,head=tip,connectivity=True,ancestry_records=len(ancestry),open_event_links=len(cards),
                independent_dag_bounds=len(bounds),stronger_count=len(strict),license_oids=len(license_oids),
                checked_title_hashes=len(titles),transition_rows=len(steps),direct_patch_checks=min(3,len(cards)),draft=len(draft))


def main():
    if not __debug__:
        raise RuntimeError('Assertions required')
    verify_registration()
    keys=sys.argv[1:]
    assert keys and keys==[k for k in FAMILIES if k in keys]
    checks=[check_repo(k) for k in keys]
    n=space()
    assert n<8_000_000_000
    items=json.loads((HERE/'inventory.json').read_bytes())['assessed']
    assert [i['project'] for i in items]==keys
    prior={k:sum(1 for _ in lines(PRIVATE.parent/'corpus'/k/'deduplicated.jsonl')) for k in OLD}
    for item,check in zip(items,checks,strict=True):
        assert item['cross_check']==prior
        assert item['dedup']['after_dedup']==check['open_event_links']
        assert item['pr_timing']['stronger_count']==check['stronger_count']
        assert item['executable_tasks_confirmed']==0
        for f,digest in item['hashes'].items():
            assert sha((PRIVATE/item['project']/f).read_bytes())==digest
        prior[item['project']]=check['open_event_links']
    matrix=json.loads((HERE/'independence.json').read_bytes())
    assert len(matrix['pairs'])==len(keys)*(len(OLD)+1)+len(keys)*(len(keys)-1)//2
    assert all(not p['shared_commits'] and not p['common_roots'] for p in matrix['pairs'])
    index={k:[] for k in keys}
    for path in sorted(PRIVATE.rglob('*')):
        if path.is_file():
            rel=path.relative_to(PRIVATE)
            root=rel.parts[1].split('.')[0] if rel.parts[0]=='git' else rel.parts[0]
            assert root in keys
            with path.open('rb') as f:
                checksum=hashlib.file_digest(f,'sha256').hexdigest()
            index[root].append(dict(path=rel.as_posix(),sha256=checksum,bytes=path.stat().st_size))
    save(HERE/'private-manifest.json',index)
    report=dict(utc=utc(),checked=checks,private_bytes=n,field_eligible=0,executed_tests=0,
                python=platform.python_version(),git=run('--version').decode().strip(),
                commitment_sha256=sha((HERE/'private-manifest.json').read_bytes()))
    save(HERE/'verification.json',report)
    print('verified',len(checks),'histories',sum(c.get('open_event_links',0) for c in checks),'event links',
          sum(c.get('draft',0) for c in checks),'draft steps',n,'bytes')


if __name__=='__main__':
    main()
