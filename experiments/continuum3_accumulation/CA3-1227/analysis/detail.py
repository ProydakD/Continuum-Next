"""Дополнительные описательные таблицы и внутренние связи. Не меняют правила исхода."""
from collections import Counter, defaultdict
from itertools import groupby
import statistics
from facts import check, digest, rows, uniq
from stats import avg, div, sub


def compare_first(root, run, observations):
    primary = uniq(rows(root/'export'/run/'primary.jsonl'))
    likeness = uniq(rows(root/'export'/run/'similarity.jsonl'))
    check(set(primary)==set(likeness)=={x['id'] for x in observations}, 'patch index')
    comparisons = defaultdict(list)
    patches = []
    for assignment in observations:
        rid = assignment['id']
        a, b = primary[rid], likeness[rid]
        check(a['source']==f'raw/{run}/packets/{rid[:20]}', 'nonlocal patch index path')
        check(a['artifacts']['patch.diff']==b['sha256'] and a['proposal_bytes']==b['byte_count'],
              'patch not on record')
        patches.append(dict(run=run, id=rid, receipt=assignment['receipt'], status=assignment['status'],
                       bytes=b['byte_count'], files=len(b['touched']), sha256=b['sha256'],
                       relative_to_lab=a['source']+'/patch.diff', response=a['response_sha256']))
        check((run=='ref1' and not b['comparisons']) or 'reference' in b['comparisons'],'missing reference')
        for other,values in b['comparisons'].items():
            both = values['intersection']
            union = values['union']
            lines = values['target_lines']
            own = values['requested_lines']
            check(0<=both<=min(own,lines) and own+lines==both+union and
                  div(both,union)==values['jaccard'] and
                  values['exact']==(values['target_sha']==digest(b['touched'])), 'similarity mismatch')
            if not assignment['patch_bytes']:
                continue
            keys = [assignment['role'],assignment['role']+':'+assignment['arm']]
            if assignment['accepted']:
                keys.append(assignment['role']+':accepted')
            for k in keys:
                comparisons[k+':'+other].append(values)
    similarity = {}
    for group, values in sorted(comparisons.items()):
        assigned = [v['jaccard'] for v in values if v['jaccard'] is not None]
        exact = [v for v in values if v['exact']]
        similarity[group] = dict(submitted=len(values), exact=len(exact), n_known=len(assigned),
                                  exact_lte_3_lines=sum(v['target_lines']<=3 for v in exact),
                                  median_jaccard=statistics.median(assigned) if assigned else None,
                                  mean_jaccard=avg(assigned), over_0_8=sum(f>.8 for f in assigned))
    return patches,similarity


def check_lineage(path, observations, plan, primary):
    lineage=uniq(rows(path))
    check(set(lineage)=={x['id'] for x in observations}, 'missing lineage row')
    for measurement in observations:
        rid=measurement['id']
        link=lineage[rid]
        actions={a['index']:a for a in primary[rid]['calls']}
        expected_reads=[i for i,a in actions.items() if a['memory'] and a['kind'] in ('read','verify')
                        and not a['error']]
        expected_writes=[i for i,a in actions.items() if a['memory'] and a['write_receipt']]
        check(link['reads']==expected_reads and link['writes']==expected_writes, 'memory call linkage')
        check(link['linked']==sorted(measurement['ancestors']) and
              link['matched_sources']==sorted(set(link['origin_steps'])&set(link['linked'])), 'expected ancestors')
        ancestors={}
        tip=plan[rid]['parent']
        while tip:
            check(tip not in ancestors and len(ancestors)<201, 'recursive prior')
            ancestors[tip]=plan[tip]['step']
            tip=plan[tip]['parent']
        check(set(link['origin_steps']) <= set(ancestors.values()),'origin outside current history')
        for hit in link['hits']:
            check(hit['call'] in expected_reads and hit['tag'] in ('prior','current_write','unmatched') and
                  hit['text_bytes']>=0 and hit['header_bytes']>=0, 'unbound returned item')
            if hit['tag']=='prior':
                check(hit['by'] in ancestors and ancestors[hit['by']]==hit['step'] and
                      hit['target']==(hit['step'] in link['linked']) and
                      hit['lag']==measurement['step']-hit['step']>=0, 'inconsistent prior')
            else:
                check(not hit['target'] and hit['lag'] is None, 'future return counted')
            if hit['action'] in ('recheck','exclude'):
                check(hit['text_bytes']==0, 'unsupported text returned')
        old=[h for h in link['hits'] if h['tag']=='prior']
        current=[h for h in link['hits'] if h['tag']=='current_write']
        n=lambda fn:sum(bool(fn(h)) for h in old)
        expected=dict(prior_n=len(old),prior_text=n(lambda h:h['text_bytes']),
                      prior_recheck=n(lambda h:h['action']=='recheck'),prior_head=n(lambda h:h['header_bytes']),
                      lagged_n=n(lambda h:h['lag']>10),lagged_text=n(lambda h:h['lag']>10 and h['text_bytes']),
                      linked_n=n(lambda h:h['target']),linked_text=n(lambda h:h['target'] and h['text_bytes']),
                      now_n=len(current),now_text=sum(h['text_bytes']>0 for h in current),
                      unknown=sum(h['tag']=='unmatched' for h in link['hits']))
        check(all(link[k]==v for k,v in expected.items()),'incorrect history count')
    return lineage


def lineage_summary(root,run,observations):
    from lineage import describe
    folder=root/'export'/run
    primary=uniq(rows(folder/'primary.jsonl'))
    plan=uniq(rows(root/'reg'/run/'plan.jsonl'))
    if run=='fresh02':
        prior=uniq(rows(root/'reg/hist02/plan.jsonl'))
        check(not prior.keys()&plan.keys(),'new id required')
        plan.update(prior)
    links=check_lineage(folder/'lineage.jsonl',observations,plan,primary)
    facts=describe(observations,list(links.values()))
    chains=[]
    for r in observations:
        link=links[r['id']]
        old=[h for h in link['hits'] if h['tag']=='prior' and h['target'] and h['lag']>10]
        if r['age'] and r['age']>10:
            delivered=[h for h in old if h['text_bytes']]
            chains.append(dict(id=r['id'],run=run,role=r['role'],arm=r['arm'],step=r['step'],slot=r['slot'],
                          stratum=r['stratum'],predecessors=r['ancestors'],
                          marker=any(r['step']-s>10 for s in link['matched_sources']),
                          identified=sorted({h['step'] for h in old}),
                          text_of=sorted({h['step'] for h in delivered}),calls=sorted({h['call'] for h in old}),
                          header_only=sorted({h['step'] for h in old if h['header_bytes'] and not h['text_bytes']}),
                          expert_chain=r['chain'],expert_dependency=r['human']['accepted_dependency'],
                          accepted=r['accepted']))
    return facts,chains


def route(block):
    """Одновременно не хуже по качеству и событиям + ниже кумулятивный расход на данном шаге."""
    report={}
    for control in 'ABC':
        left, right=block['D'],block[control]
        for field in ('full','shadow','tokens','elapsed'):
            dates=[]
            for a,b in zip(left,right):
                check(a['step']==b['step'],'unequal cost coordinate')
                delta=sub(a[field],b[field])
                dt=sub(a['stale'],b['stale'])
                dq=a['ok']-b['ok']
                if dq<0 or (delta is not None and delta>=0) or (dt is not None and dt>0):
                    status='fails'
                elif delta is None or dt is None:
                    status='unknown'
                else:
                    status='meets'
                dates.append(dict(t=a['step'],ok_delta=dq,cost_delta=delta,stale_delta=dt,result=status,
                                  threshold=delta/dq if delta is not None and delta>0 and dq>0 else None))
            reports=[]
            for label,series in groupby(dates,lambda r:r['result']):
                ls=list(series)
                reports.append([ls[0]['t'],ls[-1]['t'],label])
            earlier=False
            lost=[]
            for lo,hi,result in reports:
                if earlier and result=='fails':
                    lost.append(lo)
                    earlier=False
                elif result=='meets':
                    earlier=True
            report['D-'+control+':'+field]=dict(periods=reports,reversals=lost,by_step=dates)
    return report


def service_mix(primaries,obs):
    """Измеряем видимые действия; повтор открытия файла не равен лишней работе."""
    by_class=defaultdict(Counter)
    n=0
    for r in obs:
        primary=primaries[r['id']]
        n+=1
        check(len(primary['calls'])==r['calls'],'crossed calls')
        seen=set()
        for c in primary['calls']:
            label=c['name']+':'+c['kind']
            count=by_class[label]
            count.update(dict(calls=1,errors=int(bool(c['error'])),ms=c['elapsed'],arg_bytes=c['arg_bytes'],
                              out_bytes=c['out_bytes'],write_receipts=int(c['write_receipt'])))
            if label not in seen:
                count['sessions']+=1
            seen.add(label)
    return dict(n=n,types={name:dict(v) for name,v in sorted(by_class.items())})


def breakdown(root,run,obs):
    primary=uniq(rows(root/'export'/run/'primary.jsonl'))
    groups=defaultdict(list)
    for r in obs:
        groups[r['role']+':'+r['arm']].append(r)
    return {name:service_mix(primary,group) for name,group in sorted(groups.items())}
