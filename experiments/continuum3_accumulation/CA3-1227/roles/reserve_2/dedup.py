"""Полный пул до ручного разбора и отдельная пробная цепочка. Никаких field/cases."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import re
import sys
from common import PRIVATE, HERE, FAMILIES, RULES, encode, git, json, lines, save, sha, utc
from mine import patches, EXCLUDE
from common import OLD, PRIOR, PRIOR_DATA
from scope import out_of_scope


def windows(tokens,k):
    return {tuple(tokens[i:i+k]) for i in range(len(tokens)-k+1)}


def jaccard(a,b):
    if not a or not b:
        return 0
    common=len(a & b)
    return common/(len(a)+len(b)-common)


def patch_shingles(card,patch):
    assert sha(patch)==card['patch_sha256']
    delta=[]
    for block in re.split(r'(?m)^diff --git ',patch.decode('utf-8','replace'))[1:]:
        hdr,txt=block.split('\n',1)
        if any(hdr==f'a/{p} b/{p}' for p in card['source_paths']):
            delta.extend(s for s in txt.splitlines() if s[:1] in ('+','-') and not s.startswith(('+++','---')))
    return windows(re.findall(r'\w+|[^\s\w]','\n'.join(delta)),5)


def temporal_chain(cards,history):
    transitions=[]
    for i,c in enumerate(cards):
        k=c['first_parent_index']
        n=cards[i+1]['first_parent_index'] if i+1<len(cards) else k+1
        bridge=history[k+1:n]
        assert history[k]['rev']==c['next_rev'] and history[k]['parents'][0]==c['pre_rev']
        assert history[k]['tree']==c['next_tree'] and history[k-1]['tree']==c['pre_tree']
        after=history[n-1]
        if i+1<len(cards):
            assert after['rev']==cards[i+1]['pre_rev']
        transitions.append(dict(position=i+1,id=c['id'],pre_rev=c['pre_rev'],fix_rev=c['next_rev'],
                bridge_first_parent=[s['rev'] for s in bridge],after_rev=after['rev'],after_tree=after['tree'],
                after_manifest_sha256=cards[i+1]['pre_manifest']['manifest_sha256'] if i+1<len(cards)
                else c['fix_manifest']['manifest_sha256'],history_index=[k,n-1]))
    return transitions


class ReviewIndex:
    def __init__(self):
        self.by_id={}
        self.exact={}
        self.titles=defaultdict(set)
        self.deltas=defaultdict(set)
        self.minhash=defaultdict(set)

    def evaluate(self,card,title,patch):
        event=card['evidence']['opened']
        ident=card['id']
        exact={'issue':(card['project'],event['number']),'patch':card['code_delta_sha256'],
               'body':event['body_sha256'],'normalized_title':event['normalized_title_sha256']}
        for kind,value in exact.items():
            if (kind,value) in self.exact:
                return dict(outcome='duplicate_'+kind,other=self.exact[(kind,value)])
        tokens=re.sub(r'[\W_]+',' ',title.lower()).strip()
        sh=windows(tokens,3)
        delta=patch_shingles(card,patch)
        # Exact prefix filter for Jaccard >= .88; both lists are in the same lexical order.
        def prefix(s):
            return sorted(s)[:int(len(s)*.12)+1]
        prior=set()
        for term in prefix(sh):
            prior.update(self.titles.get(term,()))
        for term in prefix(delta):
            prior.update(self.deltas.get(term,()))
        mh=tuple(event['body_minhash'])
        if any(mh):
            prior.update(self.minhash[mh])
        warnings=[]
        for old in sorted(prior):
            old_sh,old_delta,old_mh=self.by_id[old]
            ts=jaccard(sh,old_sh)
            ds=jaccard(delta,old_delta)
            if (ts>=.88 and len(sh)>=12) or (ds>=.88 and len(delta)>=12):
                return dict(outcome='near_duplicate_quarantine',other=old,title_jaccard=round(ts,4),delta_jaccard=round(ds,4))
            if mh==old_mh and any(mh):
                warnings.append(old)
        self.by_id[ident]=(sh,delta,mh)
        for k,v in exact.items():
            self.exact[(k,v)]=ident
        for term in prefix(sh):
            self.titles[term].add(ident)
        for term in prefix(delta):
            self.deltas[term].add(ident)
        self.minhash[mh].add(ident)
        return dict(outcome='keep',body_sketch_collisions=warnings)


def write_records(path,rows):
    path.write_bytes(b''.join(map(encode,rows)))


def stage(key,index):
    d=PRIVATE/key
    pool=list(lines(d/'review_pool.jsonl'))
    history=list(lines(d/'history.jsonl'))
    trees={r['rev']:r for r in lines(d/'trees.jsonl')}
    title_path=d/'opening_titles.jsonl'
    assert sha(title_path.read_bytes())==json.loads(title_path.with_suffix('.meta.json').read_bytes())['sha256']
    titles={r['number']:r['opening_title'] for r in lines(title_path)}
    accepted=[]
    references=[]
    decisions=[]
    records={c['next_rev']:c for c in reversed(pool)}
    for rev,patch in patches(key,records):
        c=records[rev]
        event=c['evidence']['opened']
        title=titles.get(event['number'])
        if not title or EXCLUDE.search(title) or out_of_scope(key,title):
            decision={'outcome':'title_not_cleared'}
        else:
            assert sha(title.encode())==event['title_sha256']
            decision=index.evaluate(c,title,patch)
        decisions.append(dict(id=c['id'],**decision))
        if decision['outcome']!='keep':
            continue
        c['pre_manifest']=trees[c['pre_rev']]
        c['fix_manifest']=trees[c['next_rev']]
        c['body_sketch_collisions']=decision['body_sketch_collisions']
        c['review_priority']=len(accepted)+1
        c['proposal_group']='provisional' if len(accepted)<RULES['target'] else 'reserve'
        c['requirement_title_sha256']=event['title_sha256']
        accepted.append(c)
        references.append(dict(id=c['id'],project=key,number=event['number'],url=c['evidence']['url'],
             title=title,title_sha256=event['title_sha256'],body_sha256=event['body_sha256'],
             event_source=c['evidence']['event_source'],opened=event['created'],file_hour=event['file_hour'],
             bound= c['earliest_git_timestamp'],relation=c['evidence']['relation'],merged_prs=c['evidence']['merged_prs'],
             status='original_title_only_not_a_verified_spec'))
    accepted.reverse()
    references.reverse()
    transitions=temporal_chain(accepted,history)
    write_records(d/'deduplicated.jsonl',accepted)
    write_records(d/'requirements.jsonl',references)
    write_records(d/'dedup_audit.jsonl',reversed(decisions))
    write_records(d/'transitions.jsonl',transitions)
    draft=accepted[-RULES['target']:] if len(accepted)>=RULES['target'] else []
    write_records(d/'draft200.jsonl',temporal_chain(draft,history))
    summary=dict(project=key,review_pool=len(pool),after_dedup=len(accepted),draft_size=len(draft),
            reserve=max(0,len(accepted)-RULES['target']),dispositions=Counter(x['outcome'] for x in decisions),
            test_edit_signals=Counter(c['test_signal'] for c in accepted),
            links=Counter(c['evidence']['relation'] for c in accepted),
            named_lockfiles=sum(c['lockfile_seen'] for c in accepted),
            mixed_notices=sum(c['license_status']=='mixed_notices_manual_review_required' for c in accepted),
            various_body_sketch_matches=sum(bool(c['body_sketch_collisions']) for c in accepted),
            parent_trees_with_links_or_submodules=sum(bool(c['pre_manifest']['links'] or c['pre_manifest']['submodules']) for c in accepted),
            cumulative_bridge_length=sum(len(t['bridge_first_parent']) for t in transitions),
            start=history[accepted[0]['first_parent_index']]['ct'] if accepted else None,
            finish=history[accepted[-1]['first_parent_index']]['ct'] if accepted else None,
            first_parent_clock_reversals=sum(a['commit_timestamp']<b['commit_timestamp'] for a,b in zip(accepted[1:],accepted)),
            field_cases=0)
    save(d/'dedup.json',summary)
    print(key,len(accepted),summary['dispositions'],flush=True)
    return summary


def seed(index,keys):
    # Старые заголовки не выдаются, не копируются и не сохраняются:
    # в индексе только шинглы и технические ключи.
    expected={row['path']:row['sha256']
              for group in json.loads((PRIOR/'private-manifest.json').read_bytes()).values()
              for row in group}
    seed_count={}
    for key in [*OLD,*keys]:
        base=PRIOR_DATA if key in OLD else PRIVATE
        folder=base/key
        titles=folder/'opening_titles.jsonl'
        cards=folder/'deduplicated.jsonl'
        if key in OLD:
            for path in (titles,cards):
                assert expected[path.relative_to(base).as_posix()]==sha(path.read_bytes())
        by_number={e['number']:e['opening_title'] for e in lines(titles)}
        selected={c['next_rev']:c for c in reversed(list(lines(cards)))}
        for rev,patch in patches(key,selected):
            card=selected[rev]
            opened=card['evidence']['opened']
            title=by_number[opened['number']]
            assert sha(title.encode('utf-8'))==opened['title_sha256']
            outcome=index.evaluate(card,title,patch)
            assert outcome['outcome']=='keep', (card['id'],outcome)
        seed_count[key]=len(selected)
    return seed_count


if __name__=='__main__':
    index=ReviewIndex()
    keys=sys.argv[1:]
    assert keys and keys==[k for k in FAMILIES if k in keys]
    before=[k for k in FAMILIES if k<keys[0] and (PRIVATE/k/'deduplicated.jsonl').is_file()]
    loaded=seed(index,before)
    print('Comparison ledgers:',loaded,flush=True)
    for k in keys:
        stage(k,index)
        save(PRIVATE/k/'cross_check.json',loaded)
        loaded[k]=sum(1 for _ in lines(PRIVATE/k/'deduplicated.jsonl'))
