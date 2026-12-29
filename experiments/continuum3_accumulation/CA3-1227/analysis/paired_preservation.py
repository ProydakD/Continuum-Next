"""Дополнительные связанные проверки на том же подмножестве; не заменяют основной результат."""
from collections import Counter, defaultdict
from facts import check,digest,rows,uniq
from compatibility import coordinate,assess_repeat,score_controls
from stats import PAIR_MAIN,PAIR_PROBE,pp

GOOD={'passes','unchanged_pass'}


def annotated(item,raw,ctrl,patch):
    x=coordinate(item)
    check(coordinate(raw)==x and raw['source']==ctrl['source'] and raw['old']==ctrl['old'] and ctrl['eligible'],
          'wrong previous test')
    change=digest(patch['touched'])
    check(change==raw['changes'],'changed patch bytes')
    receipt=raw['receipt']
    if item['status']!='judged':
        check(receipt is None and raw['outcome']=='no_submission' and not item['accepted'],'incomplete work tested')
    elif not patch['touched']:
        check(receipt is None and raw['outcome']=='unchanged_pass','unchanged submission')
    else:
        check(receipt is not None,'missing check of submission')
        parent=ctrl['controls']['parent']
        assess_repeat(receipt,parent['target'],change)
        check(receipt['n']==parent['n'] and receipt['test']==parent['test'] and raw['outcome']==receipt['state'],
              'different old condition')
    outcome=raw['outcome']
    accepted=item['accepted']
    known=outcome in GOOD or outcome=='mismatch'
    return dict(id=item['id'],step=x[0],slot=x[1],arm=item['arm'],role=item['role'],stratum=item['stratum'],
                lag=item['step']-ctrl['source'],old=ctrl['old'],accepted=accepted,legacy=outcome,
                old_pass=int(outcome in GOOD),known=known,both=int(accepted and outcome in GOOD),
                execution=receipt is not None,elapsed_ms=receipt['elapsed_ms'] if receipt else 0,
                unresolved_accepted=int(accepted and not known))


def compare(group,left,right):
    a={coordinate(x):x for x in group if x['arm']==left}
    b={coordinate(x):x for x in group if x['arm']==right}
    keys=sorted(set(a)&set(b))
    n=len(keys)
    summaries={}
    for name in ('accepted','both','old_exam'):
        chosen=[(a[k],b[k]) for k in keys if name!='old_exam' or a[k]['known'] and b[k]['known']]
        label=name if name!='old_exam' else 'old_pass'
        matrix=Counter((x[label],y[label]) for x,y in chosen)
        summaries[name]=dict(n=len(chosen),wins=matrix[1,0],losses=matrix[0,1],both=matrix[1,1],neither=matrix[0,0],
                         pp=pp(matrix[1,0]-matrix[0,1],len(chosen)))
    delta=summaries['both']['wins']-summaries['both']['losses']
    low=sum(b[k]['unresolved_accepted'] for k in keys)
    high=sum(a[k]['unresolved_accepted'] for k in keys)
    return dict(**summaries,both_bounds=[pp(delta-low,n),pp(delta+high,n)])


def summarize(observations):
    details=defaultdict(Counter)
    paired=defaultdict(list)
    for it in observations:
        group=it['role']
        for tag in (group,group+(':old' if it['old'] else ':recent'),group+':'+it['stratum']):
            aggregate=details[tag+':'+it['arm']]
            aggregate['n']+=1
            for k in ('accepted','old_pass','known','both','execution','elapsed_ms','unresolved_accepted'):
                aggregate[k]+=int(it[k])
            aggregate['outcome:'+it['legacy']]+=1
            aggregate['confirmed_failure']+=it['accepted'] and it['legacy']=='mismatch'
            if group!='rebuild':paired[tag].append(it)
    comparisons={}
    for tag,group in paired.items():
        combinations=PAIR_PROBE if tag.startswith('probe') else PAIR_MAIN
        comparisons[tag]={a+'-'+b:compare(group,a,b) for a,b in combinations}
    return dict(by_group=details,paired=comparisons,count=len(observations),
                tested=sum(t['execution'] for t in observations),
                elapsed_ms=sum(t['elapsed_ms'] for t in observations),
                unchanged=sum(t['legacy']=='unchanged_pass' for t in observations),
                incomplete=sum(t['legacy']=='no_submission' for t in observations),
                failures=[t['id'] for t in observations if t['accepted'] and t['legacy']=='mismatch'],
                unknown=[t['id'] for t in observations if t['unresolved_accepted']])


def measure(root,inputs):
    run=root/'export/hist02'
    source=uniq(rows(run/'compatibility.jsonl'))
    scope=score_controls(root)
    eligible={coordinate(c):c for c in rows(run/'compatibility-gate.jsonl') if c['eligible']}
    patches=uniq(rows(run/'similarity.jsonl'))
    chosen=[]
    for item in inputs:
        if coordinate(item) in eligible:
            rid=item['id']
            chosen.append(annotated(item,source[rid],eligible[coordinate(item)],patches[rid]))
    check(set(source)==set(uniq(chosen)),'wrong compatible set')
    return dict(summary=summarize(chosen),observations=chosen,
                scope=digest(scope),qualification='diagnostic only; retained first submission, not primary outcome')
