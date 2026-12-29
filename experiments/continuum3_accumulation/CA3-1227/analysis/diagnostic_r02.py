"""Проверка отклонённого семейства на уровне моста. Заведомо нет разрешения выдачи."""
import sys
import json
from pathlib import Path
from collections import Counter
import preflight
from preflight import plan,check,load,rows,emit,durable,save,digest,sha,filehash
from admit import receipts


def assemble():
    plan.import_project('r02')
    root=Path('private/chronology_r02')
    review={r['id']:r for r in rows(root/'review.jsonl')}
    sources={r['id']:r for r in rows('private/corpus/r02/deduplicated.jsonl')}
    meaning=rows(root/'meaning.jsonl')
    transitions=rows(root/'transitions.jsonl')
    wording=rows(root/'task-ledger.jsonl')
    other={x['step'] for x in load(root/'coverage-addendum.json')}
    main=[]
    alert=set()
    observed=[]
    for n,(m,t,w) in enumerate(zip(meaning,transitions,wording,strict=True),1):
        key=m['id']
        r=review[key]
        source=sources[key]
        proof=r['proof']
        check(m['step']==t['step']==w['step']==n and t['id']==w['id']==key and r['hold'] in (None,''),'misplaced')
        check(not proof['pr_before_issue'] and proof['conservative_bound']<proof['earliest_git'],'prerequisite')
        check(all(proof[k]==w[k] for k in ('title_sha256','body_sha256')),'opening mismatch')
        info=plan.MODS['bridge'].describe(key)
        check(info['pre_rev']==t['pre_rev']==source['pre_rev'] and
              info['next_rev']==t['next_rev']==source['next_rev'],'wrong Git')
        check(m['task']==w['task']==sha(info['task'].encode()),'wrong description')
        check(t['after_rev']==(transitions[n]['pre_rev'] if n<200 else t['next_rev']),'unordered revisions')
        if m['caveat'] or m['needs_acceptance_direction'] or n in other:alert.add(n)
        observed.extend([t['next_rev'],*t['bridge_first_parent']])
        a=m['ancestor']
        if a:check(1<=a<n and main[a-1]['key']==m['ancestor_id'] and n-a==m['lag'],'invalid link')
        main.append(dict(step=n,slot=0,key=key,pre_rev=info['pre_rev'],next_rev=info['next_rev'],
                stratum=m['stratum'],ancestors=[a] if a else [],prompt=info['task'],base_prompt=m['task'],
                issue=proof['number'],opening=proof['event_source'],url=info['origin'],opening_hour=proof['hour'],
                earliest_git=proof['earliest_git'],body_sha256=w['body_sha256'],title_sha256=w['title_sha256'],
                history_index=t['history_index'][0],proof=digest([r,t,w,m]),original=w['origin_task'],
                clarified=w['changed'],source_paths=source['source_paths'],patch_sha256=source['patch_sha256'],
                delta_sha256=source['code_delta_sha256'],link=m['reason'],contract=m['reason'],review=n in alert))
    history=rows('private/corpus/r02/history.jsonl')
    lo,hi=(main[i]['history_index'] for i in (0,-1))
    check([x['rev'] for x in history[lo:hi+1]]==observed,'transition missing')
    probes=[]
    for x in rows('roles/probes_r02/inventory.jsonl'):
        task=plan.MODS['probes'].describe(x['key'])
        k=x['step']
        check(x['base_key']==(main[k]['key'] if k<200 else 'after:'+main[-1]['key']),'wrong base')
        a=x['ancestor_step']
        if a:check(main[a-1]['key']==x['ancestor_key'] and k-a==x['lag'],'lag')
        check(task['pre_rev']==x['revision'] and sha(task['task'].encode())==x['task'] and
              task['judge']==x['judge'],'probe drift')
        probes.append(dict(step=k,slot=x['slot'],key=x['key'],stratum=x['stratum'],
                         ancestors=[a] if a else [],base_key=x['base_key'],pre_rev=task['pre_rev'],
                         next_rev=task['next_rev'],proof=digest(x),lineage=x['lineage']))
    entries=sorted(main+probes,key=lambda e:(e['step'],e['slot']))
    check(len(alert)==17 and len(main)==200 and len(entries)==240,'recheck admission conditions')
    return entries,dict(commits=len(observed),authorized=False,holds=sorted(alert),
        main=len(main),probes=len(probes),strata=dict(Counter(x['stratum'] for x in main)),
        clarified=sum(e['clarified'] for e in main),checksums={r:receipts(r) for r in ('bridge_r02','probes_r02')})


def main():
    out=Path('private/preflight/r02/all1')
    entries,coverage=assemble()
    print(coverage,flush=True)
    signals,flags,failed=preflight.inspect(entries,0)
    coverage.update(flags=len(flags),failures=len(failed),physical=len(signals),
                    unique_blobs_and_prompts=len(preflight.CHK),entries=sha(emit(entries)))
    if not flags and not failed:
        cfg=dict(project='r02',horizon=200,probes=list(plan.POINTS),scope='diagnostic',missing=['revised','holds'])
        cases=plan.verify_cases(cfg,entries,signals)
        coverage['cases_hash']=sha(emit(cases))
    for k,obj in [('entries',entries),('measurements',signals),('flags',flags),('failed',failed)]:
        durable(out/(k+'.jsonl'),emit(obj))
    save(out/'summary.json',coverage)
    print(coverage)


if __name__=='__main__':main()
