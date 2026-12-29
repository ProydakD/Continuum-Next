"""Дополнительные источники: факты статического отбора и сверка 17 отводов, не часть поля."""
from collections import Counter
import csv
import hashlib
from facts import check, filehash, load, rows, uniq


def counts(row, verified):
    project=row['project']
    d=row['dedup']
    source=row['source']
    n=d['after_dedup']
    signal=d['test_edit_signals']
    direct=signal['test_edit']
    static=signal.get('fixture_only',0)
    prior=row['pr_timing']
    strict=prior['stronger_count']
    check(project==verified['project']==source['project']==d['project'] and
          verified['connectivity'] and source['head']==verified['head'] and not source['github']['fork']
          and source['shallow']=='false','reserve provenance')
    check(n==verified['transition_rows']==verified['checked_title_hashes']==verified['open_event_links']
          ==d['dispositions']['keep']==prior['checked']==sum(prior['outcomes'].values())==direct+static
          and direct==row['after_removing_special_fixture_signal'] and sum(row['test_method'].values())==n,
          'reserve signals')
    check(strict==verified['stronger_count']==prior['outcomes']['prior_to_git_and_pr']<=n and
          row['stricter_without_special_fixture_signal']<=min(direct,strict),'reserve stricter pool')
    check(not row['executable_tasks_confirmed'] and not d['field_cases'] and
          verified['draft']==d['draft_size']==(200 if n>=200 else 0),'reserve is not a tested pool')
    return dict(project=project,repo=source['repo'],head=source['head'],links=n,test_edits=direct,
                fixture_only=static,earlier_than_pr=strict,
                earlier_without_fixtures=row['stricter_without_special_fixture_signal'],
                field_eligible=False)


def technical(root,screened):
    pools={v['project']:v['earlier_than_pr'] for v in screened}
    pd=root/'roles/field_r09'
    native=load(pd/'native.json')
    run=load(pd/'a001.json')
    signals=rows(pd/'a001-receipts.jsonl')
    staged=Counter((x['mode'],x['stage']) for x in signals)
    check(pools['r09']==native['cases']==native['blocked_both']==800 and
          native['compiled_in_package']==native['ordinary_import_candidates_remaining']==0 and
          native['states']==1600 and len(signals)+1==run['rows']==40 and
          staged=={('package','blocked_own_extension'):27,('module','measured'):12} and
          run['stable_groups']==run['groups']==13 and run['matched'],'pandas limits')
    groups={}
    for s in signals:
        k=(s['case'],s['variant'])
        groups.setdefault(k,[]).append((s['repeat'],s['result']))
    check(len(groups)==13 and all(sorted(n for n,v in values)==[1,2,3] and
          len({h for n,h in values})==1 for values in groups.values()),'native repetition')
    check(all(s['checks']['semantic']==(s['variant'] in ('reference','alternative'))
              for s in signals if s['mode']=='module'),'restricted module control')
    ts=root/'roles/field_r11'
    screen=load(ts/'screen.json')
    before=load(ts/'totals-first.json')
    after=load(ts/'totals-api.json')
    attempts=rows(ts/'results-api.jsonl')
    check(pools['r11']==screen['strict']==499 and sum(screen['gate'].values())==499 and
          screen['gate']['review_lead']==177 and screen['title_review']['R']==195,'compiler screen')
    check(before['lock']==after['lock']==filehash(ts/'lock.json') and
          not any(v['smoke'] for v in before['setup']) and before['prefix_attempts']==0 and
          all(v['smoke'] for v in after['setup']) and
          len(uniq(attempts,'rank'))==after['prefix_attempts']==after['planned']==21 and
          Counter(x['status'] for x in attempts)==after['statuses']==
          {'infra':1,'not_validated':3,'stable_triplet':17}, 'compiler trials')
    for x in attempts:
        receipt=ts/'receipts/api/trial'/('%03d.json'%x['rank'])
        d=load(receipt)['summary']
        check(filehash(receipt)==x['receipt'] and all(x.get(k)==d.get(k) for k in
            ('key','status','wrong_passes_pair','wrong_passes_codes','reasons')),'compiler trace')
    usable=[x for x in attempts if x['status']!='infra' and 'reference_not_green' not in x['reasons']]
    pair=sum(v['wrong_passes_pair'] for v in usable)
    codes=sum(v['wrong_passes_codes'] for v in usable)
    check((len(usable),pair,codes)==(18,3,5),'compiler oracle limits')
    return dict(pandas=dict(missing_extension=native['blocked_both'],package_blocked=27,
                            private_behavior=12,elapsed_ms=run['elapsed_ms']),
                typescript=dict(remaining=screen['gate']['review_lead'],trial=after['statuses'],
                                working_reference=len(usable),pair_misses=pair,codes_misses=codes,
                                container_ms=after['elapsed_container_ms']+before['elapsed_container_ms']))


def screen(root):
    folder=root/'roles/reserve_2'
    a=load(folder/'inventory.json')
    verification=load(folder/'verification.json')
    frozen=load(folder/'registration.json')
    checked=uniq(verification['checked'],'project')
    report=[counts(x,checked[x['project']]) for x in a['assessed']]
    check([x['project'] for x in report]==list(checked)==list(frozen['families'])[:5]
          and list(a['unused'])==['r13'] and not a['field_tests'],'reserve registration')
    check(filehash(folder/'private-manifest.json')==verification['commitment_sha256'],'reserve private index')
    possible=Counter()
    for row in report:
        repo,lic,lang=frozen['families'][row['project']]
        check(row['repo']==repo, 'reserve repository mismatch')
        row.update(license_hint=lic,language=lang)
        if row['links']>=200:
            possible[lang]+=1
    pairs=load(folder/'independence.json')['pairs']
    check(len(set(tuple(sorted(p['pair'])) for p in pairs))==len(pairs)==75 and
          not any(p['common_roots'] or p['shared_commits'] or p['equal_source_blobs'] or
                  p['near_source_blobs'] for p in pairs), 'reserve overlap')
    check(possible==dict(python=1,node=1),'revisit language constraints')
    withheld=root/'roles/adjudicate_r02'
    with (withheld/'ledger.tsv').open('r',encoding='utf8',newline='') as f:
        objections=list(csv.DictReader(f,delimiter='\t'))
    review=load(withheld/'summary.json')
    check(len(uniq(objections,'step'))==review['issues']==17 and
          Counter(r['decision'] for r in objections)==review['conclusions'] and not review['eligible'] and
          sum(review['support'].values())==review['links']==143 and review['support']['reversed']==2 and
          not review['replayed'],'Prettier withheld')
    return dict(static_only=report,not_examined=list(a['unused']),history_pairs=len(pairs),
                linked=sum(x['links'] for x in report),
                stricter=sum(x['earlier_than_pr'] for x in report),pools_over_threshold=possible,
                eligible_field=0,prettier_review=review,technical=technical(root,report))


def local(root,lab):
    """Фиксированные объекты и источники второго резерва. Без обхода произвольных путей."""
    from integrity import rel
    manifest=load(root/'roles/reserve_2/private-manifest.json')
    base=lab/'private/reserve_2'
    files=uniq([f for group in manifest.values() for f in group],'path')
    check(len(files)==192 and base.resolve()==base,'reserve files')
    for name,value in files.items():
        path=base/rel(name)
        check(path.resolve()==path and path.stat().st_size==value['bytes'],'reserve local path')
        with path.open('rb') as f:
            check(hashlib.file_digest(f,'sha256').hexdigest()==value['sha256'],'reserve local source changed')
    return len(files)
