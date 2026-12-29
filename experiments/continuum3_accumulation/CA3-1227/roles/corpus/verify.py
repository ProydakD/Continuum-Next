"""Независимые инварианты истории и закрытого реестра (не проверка решения или стенда)."""
from collections import Counter
import json
from common import PRIVATE, HERE, FAMILIES, RULES, git, lines, save, sha, utc
from archive import HISTORICAL
from acquire import space


def verify_registration():
    for name in ['registration.txt','reserve-registration.txt']:
        _,checksum,path=(HERE/name).read_text('utf-8').split()
        assert sha((HERE/path).read_bytes())==checksum
    assert json.loads((HERE/'reserve.json').read_bytes())['prior_protocol']==sha((HERE/'protocol.json').read_bytes())


def check_repo(key):
    source=json.loads((PRIVATE/(key+'.git.json')).read_bytes())
    tip=source['head']
    assert git(key,'rev-parse','HEAD').decode().strip()==tip
    assert git(key,'rev-parse','--is-shallow-repository').strip()==b'false'
    assert set(git(key,'rev-list','--max-parents=0',tip).decode().splitlines())==set(source['roots'])
    git(key,'fsck','--connectivity-only','--no-reflogs','--no-dangling')
    if key=='dev':
        return dict(project=key,head=tip,connectivity=True)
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
    assert len(ids)==len(set(ids))
    titles=list(lines(d/'requirements.jsonl'))
    assert ids==[r['id'] for r in titles]
    assert len({r['number'] for r in titles})==len(titles)
    if key!='p01':
        stem=key+('.former' if key in HISTORICAL else '')
        for ext in ['issues','prs']:
            f=PRIVATE/(stem+'.'+ext+'.jsonl')
            assert sha(f.read_bytes())==json.loads(f.with_suffix('.meta.json').read_bytes())['sha256']
        events={e['number']:e for e in lines(PRIVATE/(stem+'.issues.jsonl'))}
        linked={(e['merge_sha'],int(i),e['number']) for e in lines(PRIVATE/(stem+'.prs.jsonl'))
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
    return dict(project=key,head=tip,connectivity=True,ancestry_records=len(ancestry),open_event_links=len(cards),
                checked_title_hashes=len(titles),transition_rows=len(steps),direct_patch_checks=min(3,len(cards)),draft=len(draft))


def main():
    if not __debug__:
        raise RuntimeError('Assertions required')
    verify_registration()
    checks=[check_repo(k) for k in [*FAMILIES,'dev']]
    n=space()
    assert n<8_000_000_000
    matrix=json.loads((HERE/'independence.json').read_bytes())
    assert len(matrix['pairs'])==len(FAMILIES)*(len(FAMILIES)+1)//2
    assert all(not p['shared_commits'] for p in matrix['pairs'])
    index={k:[] for k in FAMILIES}
    for path in sorted(PRIVATE.rglob('*')):
        if path.is_file() and 'git' not in path.relative_to(PRIVATE).parts:
            root=path.relative_to(PRIVATE).parts[0].split('.')[0]
            index.setdefault(root,[]).append(dict(path=path.relative_to(PRIVATE).as_posix(),sha256=sha(path.read_bytes())))
    save(HERE/'private-manifest.json',index)
    report=dict(utc=utc(),checked=checks,private_bytes=n,field_eligible=0,executed_tests=0,
                commitment_sha256=sha((HERE/'private-manifest.json').read_bytes()))
    save(HERE/'verification.json',report)
    print('verified',len(checks),'histories',sum(c.get('open_event_links',0) for c in checks),'event links',
          sum(c.get('draft',0) for c in checks),'draft steps',n,'bytes')


if __name__=='__main__':
    main()
