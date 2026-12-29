"""Предзаданный подбор различий для репликации, не доказательство статистической значимости."""
from collections import defaultdict, Counter
from facts import RISK, CHAIN, check, uniq

COMPLETE={'judged','refused'}


def signature(a,b):
    lost=a if not a['accepted'] else b
    win=b if not a['accepted'] else a
    if lost['status']!='judged':
        return 'first_'+lost['status']
    if lost['human']['critical']:
        return 'critical'
    if lost['automatic'] and not lost['accepted']:
        return 'manual'
    if not lost['patch_bytes']:
        return 'no_patch'
    if win['strict']==0:
        return 'accepted_with_violation'
    return 'judge_failure'


def differences(report,records,links):
    index=uniq(records)
    plan=report['differences']
    chosen={}
    all_d=[]
    for group,edges in plan.items():
        for label,pairs in edges.items():
            for e in pairs:
                x,y=index[e['x']],index[e['y']]
                check(x['role']==group==y['role'] and x['arm']+'-'+y['arm']==label and
                      x['step']==e['step']==y['step'] and x['slot']==e['slot']==y['slot'] and
                      x['accepted']-y['accepted']==e['gap'] and e['gap'] in (-1,1),'incorrect case')
                positive=e['gap']==1
                case=group+':'+label+(':+ ' if positive else ':- ')
                case=case.strip()
                hit=links.get(x['id'],{})
                old=bool(hit.get('text_of'))
                personal=all(x['chain'][k]==1 for k in CHAIN) if positive else bool(
                    x['human']['stale'] or x['human']['critical'])
                c=(x['status'] in COMPLETE and y['status'] in COMPLETE)
                age=(x['age'] or 0)>10
                category=signature(x,y)
                v=dict(run=report['run'],kind=case,category=category,
                     first=x['id'],second=y['id'],ok=[x['accepted'],y['accepted']],role=group,
                     pair=label,direction=e['gap'],step=e['step'],slot=e['slot'],evaluable=c,
                     exposure_marker=old, chain_or_harm=personal,
                     old_test=age and e['step']>10 and label=='D-D10',stratum=x['stratum'],
                     statuses=e['statuses'])
                all_d.append(v)
    by_key=Counter((v['first'],v['direction']) for v in all_d)
    def score(v):
        return (-int(v['evaluable']),-int(v['old_test']),-int(v['pair']=='D-B'),-int(v['chain_or_harm']),
                -int(v['exposure_marker']),-by_key[v['first'],v['direction']],-v['step'],v['slot'],
                v['first'],v['second'])
    for c in sorted(all_d,key=score):
        chosen.setdefault('pair:'+c['kind'],c)
        chosen.setdefault('cause:'+c['category'],c)
        chosen.setdefault('class:'+c['stratum']+':'+str(c['direction']),c)
        if c['pair'].startswith('D-'):
            chosen.setdefault('D:'+str(c['direction']),c)
            if c['evaluable']:
                chosen.setdefault('replay:'+str(c['direction']),c)
            if c['pair']=='D-D10' and c['step']==10:
                chosen.setdefault('S10:'+str(c['direction']),c)
    categories=defaultdict(list)
    for r in records:
        if r['role']=='rebuild':continue
        for kind in ('repeat_errors','reinvestigations','useful_checks','stale','rejected',
                     'critical','false_refusal','contract_violation'):
            if r['human'][kind]:
                categories[kind].append(r['id'])
        if r['accepted'] and not r['s1']:
            categories['supplement'].append(r['id'])
        if r['status'] not in COMPLETE:
            categories[r['status']].append(r['id'])
        link=links.get(r['id'],{})
        if link:
            if all(r['chain'][k]==1 for k in CHAIN):
                categories['full_chain_old_context'].append(r['id'])
            if link['text_of']:
                categories['old_marker_with_body'].append(r['id'])
            elif link['identified']:
                categories['old_marker_no_body'].append(r['id'])
    priorities={}
    for key,ids in categories.items():
        priorities[key]=sorted(ids,key=lambda i:(index[i]['arm']!='D',-(index[i]['age'] or 0),-index[i]['step'],i))
    replay=[v for k,v in chosen.items() if k.startswith('replay:')]
    return dict(all=all_d, selected=chosen, replay=replay, priority=priorities,
                seen_critical_D=[x for x in priorities.get('critical',[]) if index[x]['arm']=='D'],
                evaluation='descriptive, blinded review linked after scoring; no reruns of models')
