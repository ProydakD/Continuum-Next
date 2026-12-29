"""Отбор только статических кандидатов. Исходный код из Git не импортируется."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import re
import sys
from common import PRIVATE, FAMILIES, RULES, encode, git, json, lines, save, sha, utc
from archive import HISTORICAL

WINDOW=(1420070400, 1735689600)
CAP=RULES['maxima']
OLD_CODE={
    'p01':r'django/(?:template|forms|utils)/.+\.py',
    'p02':r'(?:src/)?sqlfluff/(?:core/(?:parser|rules|dialects|linter)|dialects|rules|utils)/.+\.py',
    'p03':r'(?:src/)?(?:_pytest|pytest)/.+\.py',
    'p04':r'sphinx/.+\.py',
    'p05':r'lib/rules/.+\.js',
    'r01':r'(?:src/)?flask/.+\.py',
    'r02':r'src/.+\.[cm]?[jt]sx?',
    'r03':r'src/lib/.+\.js',
    'r04':r'(?:src/)?click/.+\.py',
    'r05':r'(?:src|lib)/rules/.+\.[cm]?js',
    'r06':r'mypy/(?:check[a-z_]*|semanal[a-z_]*|type[a-z_]*|parse|fastparse|infer|expandtype|constraints|erasetype|join|meet|nodes|subtypes|messages|solve|argmap|maptype|applytype|traverser|binder|literals|patterns|reachability|typeops|visitor|narrowtype)\.py',
    'r07':r'pydantic/(?:main|fields|validators|class_validators|schema|types|dataclasses|generics|typing|errors|error_wrappers|json|datetime_parse|utils|config|parse|color|tools)\.py',
}
from scope import CODE, EXTRA_CODE, out_of_scope, fixture_pair, test_baseline
TEST=re.compile(r'(?:^|/)(?:test|tests|testing|__tests__)/')
TEST_EXT=re.compile(r'\.(?:[cm]?[jt]sx?|py|ya?ml|sql|snap|css|scss|less)$')
SOURCE_EXT=re.compile(r'\.(?:[cm]?[jt]sx?|py)$')
EXCLUDE=re.compile(r'''securit|vulnerab|credential|exploit|passw[o0]rd|private[ _-]?key|cryptogra|decrypt|encrypt|cipher|csrf|[ ]xss|injection.attack|token.leak|api.key[=:]|personal.data|confidential|cve-[0-9]|(?:^|\W)(?:auth(?:entication|orization|orisation)?|cookies?|sessions?|ssl|tls|oauth|secrets?|proxy|socket|network|curl|requests\.get|ssh|sftp|ftp|smtp|eval|exec|subprocess|popen|pickle|unsafe|sensitive|docker|kubernetes|bcrypt|argon2|rsa|sha256|aes|openssl|certifi|sqli|redos|email|mailto|passwords?|users?|login|logout|malware|payload|deseriali[sz]e)(?:$|\W)|[0-9a-z._%+-]+@[0-9a-z.-]+[.][a-z]{2,}''',re.I)
BAD_PATH=re.compile(r'(?:^|/)(?:\.git.*|ci|node_modules|vendor|dist|build|generated|snapshots|locale|locales|translations|third.party|.circleci|.tox|migrations|\.env|releases|.devcontainer)(?:/|$)|(?:^|/)(?:package(-lock)?\.json|yarn\.lock|pnpm-lock\.yaml|pyproject\.toml|setup\.py|setup\.cfg|tox\.ini|requirements[^/]*\.txt|Dockerfile|Makefile|noxfile\.py|.*\.min\.js)$',re.I)
META_CHANGE=re.compile(r'^(?:revert|backport|release|merge (?:branch|remote)|bump |chore[:(]|docs?[:(]|style[:(]|format[:(]|update dependencies)',re.I)
REF=re.compile(r'(?<![\w/])#([0-9]{1,8})\b')
CLOSE=re.compile(r'(?i)\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|address(?:es|ed)?)[: ]+(?:ticket |issue )?#([0-9]{1,8})\b')
MARKER=re.compile(r'(?im)^[+][^+].*?(?:\bassert|\btest[_ (]|\bit\(|\bexpect\(|\bvalid:|\binvalid:|\boutput:|\berrors:|\bcode:|\braises\(|\bmessageId:|\b(?:pass|fail)_str:|\b(?:pass|fail)_sql:|>>>|\b(?:equal|ok)\()')
PATCHES=re.compile(rb'(?m)^([a-f0-9]{40})\n(?=diff --git )')


def graph(key, head):
    history={}
    for line in git(key,'log','--format=%H %T %at %ct %P',head).decode().splitlines():
        rev,tree,at,ct,*parents=line.split()
        history[rev]=(tree,int(at),int(ct),parents)
    # First-parent partition, not a date sort. No side branch can introduce a
    # solution earlier than a presumed merge time unnoticed by this timestamp check.
    chain=[]
    while True:
        chain.append(head)
        ps=history[head][3]
        if not ps:
            break
        head=ps[0]
    chain.reverse()
    seen=set()
    bounds={}
    for rev in chain:
        stack=[rev]
        additions=[]
        while stack:
            c=stack.pop()
            if c in seen:
                continue
            seen.add(c)
            additions.append(c)
            stack.extend(history[c][3])
        bounds[rev]=min(min(history[c][1:3]) for c in additions),len(additions)
    assert len(history)==len(seen)
    return history,chain,bounds


def stats(key, tip):
    # NUL-delimited commits; Git quotes unusual filenames; reject these rather than unescape.
    raw=git(key,'log','--first-parent','--diff-merges=first-parent','--format=%x00%H%x00%B%x00',
            '--find-renames=50%','--numstat','--no-ext-diff','--no-textconv',
            '--since-as-filter=2015-01-01T00:00:00Z',tip)
    items=raw.split(b'\x00')
    assert len(items)%3==1
    for i in range(1,len(items),3):
        rev,msg,nums=items[i:i+3]
        yield rev.decode(),msg.decode('utf-8','replace'),nums.strip().splitlines()


def basic(key,msg,nums):
    if not nums or len(nums)>CAP['changed_files']:
        return 'files'
    rows={}
    for line in nums:
        a,d,path=line.decode('utf-8','replace').split('\t',2)
        if not a.isdigit() or not d.isdigit() or ' => ' in path or path.startswith('"'):
            return 'nontext_or_rename'
        rows[path]=(int(a),int(d))
    churn=sum(a+d for a,d in rows.values())
    if churn>CAP['changed_lines']:
        return 'churn'
    tests=[p for p in rows if TEST.search(p) and TEST_EXT.search(p)]
    if fixture_pair(key,rows):
        tests.extend(p for p in rows if test_baseline(key,p))
    if key=='r11' and any(not p.startswith(('tests/baselines/reference/','tests/cases/compiler/','tests/cases/conformance/','src/compiler/')) for p in rows):
        return 'outside_static_diagnostics'
    if key=='r10' and any(re.search(r'/(?:exec|runtime|run|integration|runtime-corejs\\d*)(?:[./]|$)',p) for p in rows):
        return 'execution_fixture'
    if key=='r06':
        tests.extend(p for p in rows if re.fullmatch(r'test-data/unit/[^/]+\.test',p))
    sources=[p for p in rows if p not in tests and re.fullmatch(CODE[key],p)]
    if any(EXTRA_CODE.search(p) for p in rows):
        return 'compiled_or_configuration'
    if any(out_of_scope(key,p) for p in rows):
        return 'topic_path'
    if not sources or not tests:
        return 'scope_or_no_tests'
    if any(SOURCE_EXT.search(p) and p not in tests+sources for p in rows):
        return 'other_source'
    nc=sum(sum(rows[p]) for p in sources)
    nt=sum(rows[p][0] for p in tests)
    if not CAP['min_production_lines']<=nc<=CAP['production_lines'] or len(sources)>CAP['production_files'] or nt<CAP['min_added_test_lines']:
        return 'code_test_limits'
    if META_CHANGE.match(msg) or any(BAD_PATH.search(p) for p in rows):
        return 'infrastructure_or_meta'
    # Trailers such as Signed-off-by are stripped, never persisted.
    msg=re.split(r'(?im)^(?:signed-off-by|co-authored-by|reviewed-by|thanks-to|acked-by):',msg)[0]
    if EXCLUDE.search(msg) or out_of_scope(key,msg.replace('https://github.com/'+FAMILIES[key][0]+'/issues/','#')) or any(EXCLUDE.search(p) for p in rows):
        return 'excluded_topic'
    return dict(test_paths=tests, source_paths=sources, changed_files=len(rows),changed_lines=churn,
                source_lines=nc, test_lines_added=nt,other_paths=[p for p in rows if p not in tests+sources])


def patches(key,selected):
    request=b''.join(f'{r} {c["pre_rev"]}\n'.encode() for r,c in selected.items())
    raw=git(key,'diff-tree','--stdin','--no-ext-diff','--no-textconv','--no-renames',
            '--full-index','--diff-algorithm=myers','--no-color','--no-indent-heuristic','-p','-U3',input=request)
    records=PATCHES.split(raw)
    assert not records[0], records[0][:60]
    assert len(records)==1+2*len(selected),(len(records),len(selected))
    for j in range(1,len(records),2):
        yield records[j].decode(),records[j+1]


def inspect_patch(key,card,patch):
    tests=[]
    code=[]
    if b'GIT binary patch' in patch or b' 120000' in patch or b' 160000' in patch:
        return 'binary_or_link'
    for block in re.split(r'(?m)^diff --git ',patch.decode('utf-8','replace'))[1:]:
        hdr=block.split('\n',1)[0]
        body=block.split('\n',1)[1]
        delta='\n'.join(s for s in body.splitlines() if s[:1] in ('+','-') and not s.startswith(('+++','---')))
        # Ссылка в changelog сама по себе не обращение к сети.
        # EXCLUDE применяется ко всему патчу, включая периферийные файлы.
        if any(hdr==f'a/{p} b/{p}' for p in card['source_paths']+card['test_paths']) and out_of_scope(key,delta):
            return 'topic_patch'
        if EXCLUDE.search(body):
            return 'excluded_patch'
        if any(hdr==f'a/{p} b/{p}' for p in card['test_paths']):
            tests.append(body)
        elif any(hdr==f'a/{p} b/{p}' for p in card['source_paths']):
            code.append(body)
    if not tests or not code:
        return 'ambiguous_diff'
    joined='\n'.join(tests)
    markers=len(MARKER.findall(joined))
    if key=='r06':
        markers+=len(re.findall(r'(?m)^\+.*(?:\[case |# [ENW]: |reveal_type\(|\[(?:out|builtins)\])',joined))
    # Fixture changes require manual contract replay; keep distinct from executable test edits.
    if not markers and not any(p.endswith(('.snap','.sql','.yml','.yaml')) for p in card['test_paths']):
        pair=fixture_pair(key,card['test_paths'])
        if not pair:
            return 'no_test_signal'
        card['fixture_pair']=pair
    changed=[s for b in code for s in b.splitlines() if s[:1] in ('+','-') and not s.startswith(('+++','---'))]
    groups=[[re.sub(r'\s+', '',s[1:]) for s in changed if s[0]==sign and s[1:].strip()
             and not s[1:].lstrip().startswith(('#','//','/*','*'))] for sign in '+-']
    if groups[0]==groups[1] or sum(map(len,groups))<2:
        return 'nonbehavioral'
    if groups[0] and groups[1] and [re.sub(r'[a-zA-Z_$][a-zA-Z_$0-9]*','v',s) for s in groups[0]]==[re.sub(r'[a-zA-Z_$][a-zA-Z_$0-9]*','v',s) for s in groups[1]]:
        return 'possible_rename'
    card.update(patch_sha256=sha(patch),code_delta_sha256=sha(encode(groups)),test_signal_count=markers,
                test_signal='test_edit' if markers else 'fixture_only')
    return None


def archive(key):
    issues=defaultdict(list)
    prs=defaultdict(list)
    if key=='p01':
        return issues,prs
    for mode in ('issues','prs'):
        suffix='.former' if key in HISTORICAL else ''
        path=PRIVATE/key/(mode+'.jsonl')
        meta=json.loads(path.with_suffix('.meta.json').read_bytes())
        assert sha(path.read_bytes())==meta['sha256']
        for row in lines(path):
            if mode=='issues':
                issues[row['number']].append(row)
            elif row['action']=='closed' and row['merged'] and row['merge_sha']:
                prs[row['merge_sha']].append(row)
    return issues,prs


def identify(key,rev,msg,card,issues,prs):
    repo=FAMILIES[key][0]
    msg=msg.replace('https://github.com/'+repo+'/issues/','#')
    ids={int(i) for i in REF.findall(msg)}|{int(i) for i in CLOSE.findall(msg)}
    strong={int(i) for i in CLOSE.findall(msg)}
    links=defaultdict(list)
    ticket_files=set()
    if key=='p03':
        ticket_files={int(m.group(1)) for path in card['other_paths']
                      if (m:=re.fullmatch(r'changelog/([0-9]+)\.[a-z_]+\.rst',path))}
        ids.update(ticket_files)
    for pr in prs.get(rev,[]):
        for i in pr['refs']:
            links[int(i)].append(pr['number'])
            ids.add(int(i))
            strong.add(int(i))
    refs=[]
    for number in sorted(ids):
        if key=='p01':
            url='https://code.djangoproject.com/ticket/'+str(number)
        else:
            url=f'https://github.com/{repo}/issues/{number}'
        ref=dict(number=number, url=url, relation=('merged_pr_closure' if number in links else
                 'changeset_closure' if number in strong else 'issue_changelog' if number in ticket_files else
                 'mention_only'),merged_prs=links.get(number,[]))
        events=issues.get(number,[])
        if len(events)==1:
            e=events[0]
            ref['opened']=e
            # Bound by the end of the GH Archive hour; missing events are not reconstructed.
            bound=max(e['created'],e['file_hour']+3600,e['updated'])
            ref['event_precedes_change']=bool(e['created']>0 and e['file_hour']>0 and bound<card['earliest_git_timestamp'])
            hour=datetime.fromtimestamp(e['file_hour'],tz=timezone.utc)
            ref['event_source']=f'https://data.gharchive.org/{hour:%Y-%m-%d}-{hour.hour}.json.gz'
        refs.append(ref)
    card['requirement_refs']=refs
    card['prior_evidence']=[r['number'] for r in refs if r.get('event_precedes_change') and r['relation']!='mention_only']
    card['requirement_existed_before_solution']=None
    card['status']='prior_open_event_needs_review' if len(card['prior_evidence'])==1 else 'unresolved_source'


def mine(key):
    t0=utc()
    src=json.loads((PRIVATE/key/'git.json').read_bytes())
    tip=src['head']
    dest=PRIVATE/key
    dest.mkdir(exist_ok=True)
    history,chain,bounds=graph(key,tip)
    position={r:i for i,r in enumerate(chain)}
    issues,prs=archive(key)
    reject={}
    selected={}
    messages={}
    for rev,msg,nums in stats(key,tip):
        tree,at,ct,ps=history[rev]
        if not WINDOW[0]<=ct<WINDOW[1]:
            continue
        if key=='r07' and ct>=1640995200:
            reject[rev]='outside_pure_python_era'
            continue
        if not ps or history[ps[0]][2]>ct:
            reject[rev]='root_or_clock'
            continue
        rec=basic(key,msg,nums)
        if isinstance(rec,str):
            reject[rev]=rec
            continue
        selected[rev]=dict(rec,id=key+'-'+rev[:16], project=key, origin_url=f"https://github.com/{src['repo']}/commit/{rev}",
                           license=FAMILIES[key][1],license_status='expected_not_yet_verified', pre_rev=ps[0],next_rev=rev,
                           pre_tree=history[ps[0]][0],next_tree=tree,first_parent_index=position[rev],
                           earliest_git_timestamp=bounds[rev][0],newly_reachable_commits=bounds[rev][1],
                           commit_timestamp=ct,author_timestamp=at,historical_or_authored='historical_lead')
        messages[rev]=msg
    for rev,patch in patches(key,selected):
        card=selected[rev]
        reason=inspect_patch(key,card,patch)
        if reason:
            reject[rev]=reason
            del selected[rev]
        else:
            identify(key,rev,messages[rev],card,issues,prs)
    coverage={r for r in chain if WINDOW[0]<=history[r][2]<WINDOW[1]}
    assert coverage==set(selected)|set(reject)
    with (dest/'history.jsonl').open('wb') as f:
        for i,r in enumerate(chain):
            f.write(encode(dict(index=i,rev=r,tree=history[r][0],ct=history[r][2],parents=history[r][3],
                                outcome=reject.get(r,'candidate' if r in selected else 'outside_window'))))
    with (dest/'candidates.jsonl').open('wb') as f:
        for r in chain:
            if r in selected:
                f.write(encode(selected[r]))
    summary=dict(started=t0,ended=utc(),project=key,head=tip,history_commits=len(history),first_parent_commits=len(chain),
                 within_window=len(coverage),rejections=Counter(reject.values()),candidates=len(selected),
                 status=Counter(c['status'] for c in selected.values()),
                 tests=Counter(c['test_signal'] for c in selected.values()),
                 any_prior=sum(any(r.get('event_precedes_change') for r in c['requirement_refs']) for c in selected.values()))
    save(dest/'mining.json',summary)
    print(key,len(selected),summary['status'],flush=True)


if __name__=='__main__':
    for key in sys.argv[1:]:
        mine(key)
