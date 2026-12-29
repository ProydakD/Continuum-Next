"""Дополнительные контрольные задания: одна и та же маска для обоих плеч каждой пары."""
from collections import Counter
import re
from facts import K,check,digest,filehash,load,rows,sha,uniq
from stats import CONDITIONS
from supplement import HEX,raw_edits

ROLES={'hist02':'review_probes_p02','hist05':'review_probes_p05'}
CONTRASTS={'H':'D10','M':'D0','D-A':'A','D-B':'B','D-C':'C'}
POSITIONS=[(s,i) for s in K for i in range(1,9)]


def positions(items):
    items=list(items)
    ix={(v['step'],v['slot']):v for v in items}
    check(len(ix)==len(items) and set(ix)==set(POSITIONS),'need all forty registered positions')
    return ix


def enrollment(root,run):
    role=root/'roles'/ROLES[run]
    regs=positions(load(role/'REGISTER.json')['rows'] if run=='hist02' else rows(role/'register.jsonl'))
    cards=positions(c for c in rows(root/'export'/run/'cards.jsonl') if c['slot'])
    for k,c in cards.items():
        r=regs[k]
        check(r['key_sha']==sha(c['key'].encode()) and HEX.fullmatch(r['probes']) and
              all(c[n]==r[n] for n in ('task','judge')),'wrong probe assignment')
    return cards,regs


def binding(root,run):
    role=root/'roles'/ROLES[run]
    gate=load(root/'journal'/('probe-check-'+run+'.json'))['frozen_files']
    for k,h in gate.items():
        check(filehash(root/k)==h,'changed probe contract '+k)
    check(all('roles/'+role.name+'/'+s in gate for s in ('SHA256SUMS','secondary.py','mask.json')),
          'unlocked control')
    cards,regs=enrollment(root,run)
    lock=role/'mask.json'
    mask=load(lock)
    scope=positions(mask['rows' if run=='hist02' else 'slots'])
    protected=[]
    active={}
    for k in POSITIONS:
        m=scope[k]
        r=regs[k]
        chosen=m['eligible' if run=='hist02' else 'admitted']
        check(isinstance(chosen,bool) and chosen==(not m['reasons']) and
              all(m[a]==r[a] for a in ('step','slot','key_sha','probes')),'probe mask mismatch')
        variants=m['outcomes']['P']
        p=variants if run=='hist02' else variants[0] if variants[0]==variants[1] else 'unstable'
        if chosen:
            check(r['clear'] and p in ('pass','fail'),'unresolved probe')
            protected.append({a:r[a] for a in ('step','slot','key_sha','probes')})
        cases=r['cases' if run=='hist02' else 'targets']
        active[k]=dict(selected=chosen,probes=r['probes'],tags=[v['tag'] for v in cases],mutant=p)
    check(mask['selected']==protected,'altered selection')
    return cards,active,filehash(lock)


def selection(root,run):
    area=root/'export'/run
    check((root/'journal'/(run+'-closed.json')).is_file() and
          filehash(area/'primary.jsonl')==load(area/'attestation.json')['prefix_sha256'],
          'closed first submission set required')
    cards,active,lock=binding(root,run)
    primary=uniq(rows(area/'primary.jsonl'))
    similar=uniq(rows(area/'similarity.jsonl'))
    schedule=rows(root/'reg'/run/'plan.jsonl')
    check(set(primary)==set(similar) and set(primary)<=set(uniq(schedule)),'incomplete patch map')
    for p in schedule:
        rid=p['id']
        if rid not in primary or not p['slot']:continue
        pos=p['step'],p['slot']
        c,m=cards[pos],active[pos]
        first=primary[rid]
        check(first['source']==f"raw/{run}/packets/{rid[:20]}" and p['role']=='probe'
              and p['arm'] in CONDITIONS and c['visible']==first['visible'] and
              all(c[n]==p[n] for n in ('task','judge','snapshot','stratum')),'probe sources')
        artifacts=first['artifacts']
        check(artifacts['patch.diff']==similar[rid]['sha256'],'proposal mismatch')
        link=dict(id=rid,run=run,arm=p['arm'],role=p['role'],step=pos[0],slot=pos[1],stratum=p['stratum'],
                  status=first['judgment']['status'],response=first['response_sha256'],
                  proposal=artifacts['patch.diff'],changes=artifacts['changes.json'],task=c['task'],
                  judge=c['judge'],visible=c['visible'],snapshot=c['snapshot'],lock=lock,
                  selected=m['selected'],probes=m['probes'])
        yield link,m,digest(similar[rid]['touched']),c['key']


def required(link):
    return link['selected'] and link['status'] in ('judged','refused')


def verify_answer(answer,tags):
    check(set(answer)=={'total','status','observed','issues'} and type(answer['total'])==int and
          (len(tags)==answer['total']>0 or answer['total']==0 and answer['issues']==[
              dict(case=0,tag='run',status='technical',reason='binding')]) and
          isinstance(answer['issues'],list),'probe answer')
    seen=set()
    issues=set()
    for issue in answer['issues']:
        i=issue['case']
        check(set(issue)=={'case','tag','status','reason'} and type(i)==int and i not in seen and
              (1<=i<=len(tags) and issue['tag']==tags[i-1] or
               i==0 and issue['tag']=='run' and issue['status']=='technical') and
              issue['status'] in ('technical','fail','review') and
              re.fullmatch('[a-zA-Z0-9_-]{1,48}',issue['reason']),'probe reason')
        seen.add(i)
        issues.add(issue['status'])
    status=next((x for x in ('technical','review','fail') if x in issues),'pass')
    value=answer['observed']
    check(answer['status']==status and ((value is None and status=='technical') or
          (isinstance(value,str) and HEX.fullmatch(value) and status!='technical')),'probe evidence')


def verify(row,link,mask,edit):
    check(row['source']==link and row['edit']==edit and row['link']==digest({k:v for k,v in row.items() if k!='link'})
          and type(row['elapsed_ms'])==int and row['elapsed_ms']>=0 and link['probes']==mask['probes']
          and link['selected']==mask['selected'],'wrong receipt binding')
    answers=row['answers']
    check(isinstance(answers,list) and len(answers)==(2 if required(link) else 0),'wrong secondary call count')
    check(all(len(row[k])==len(answers) for k in ('times','receipts','durations')) and
          sum(row['durations'])==row['elapsed_ms'],'missing performance receipts')
    if not answers:
        return 'not_submitted' if link['selected'] else 'not_selected'
    for n,answer in enumerate(answers):
        verify_answer(answer,mask['tags'])
        signature=digest(dict(source=link,edit=edit,attempt=n+1))
        t,d=row['times'][n],row['durations'][n]
        check(type(t)==int and t>0 and type(d)==int and d>=0 and row['receipts'][n]==digest(dict(
              assignment=signature,answer=answer,utc_start_ms=t,elapsed_ms=d)),'attempt receipt mismatch')
    if answers[0]!=answers[1]:return 'unstable'
    return answers[0]['status']


def outcomes(r):
    y=int(r['accepted'])
    state=r['additional']
    check(state in ('pass','fail','unstable','technical','review','not_submitted') and
          (not y or state!='not_submitted'),'unknown or impossible second test')
    return y,y*int(state=='pass'),y*int(state!='fail')


def totals(items):
    selected=[r for r in items if r['selected']]
    outcomes_=[outcomes(r) for r in selected]
    n=len(selected)
    return dict(reached=len(items),n=n,accepted=sum(x for x,_,_ in outcomes_),
                joint_min=sum(x for _,x,_ in outcomes_),joint_max=sum(x for _,_,x in outcomes_),
                accepted_but_failed=sum(int(r['accepted'] and r['additional']=='fail') for r in selected),
                statuses=dict(Counter(r['additional'] for r in selected)))


def contrast(items,other):
    arms={arm:{v['slot']:v for v in items if v['arm']==arm and v['selected']} for arm in ('D',other)}
    pairs=[]
    for slot in sorted(arms['D'].keys()&arms[other].keys()):
        a,b=arms['D'][slot],arms[other][slot]
        check(a['step']==b['step'] and a['stratum']==b['stratum'] and a['probes']==b['probes'],
              'unmatched controls')
        ap,al,au=outcomes(a)
        bp,bl,bu=outcomes(b)
        pairs.append(dict(slot=slot,stratum=a['stratum'],D=a['id'],control=b['id'],primary=ap-bp,
                          confirmed=al-bl,low=al-bu,high=au-bl,
                          dispositions=[a['additional'],b['additional']]))
    n=len(pairs)
    def rate(k):
        return 100*sum(v[k] for v in pairs)/n if n else None
    return dict(n=n,primary_pp=rate('primary'),confirmed_pp=rate('confirmed'),
                low_pp=rate('low'),high_pp=rate('high'),
                forced_changes=[v['slot'] for v in pairs if not v['low']<=v['primary']<=v['high']],
                possible_changes=[v['slot'] for v in pairs if v['low']!=v['high'] and
                                  v['low']<=v['primary']<=v['high']],pairs=pairs)


def growth(contrasts):
    h50=contrasts[50]['H']
    h200=contrasts[200]['H']
    if not h50['n'] or not h200['n']:return None
    return dict(n50=h50['n'],n200=h200['n'],primary_pp=h200['primary_pp']-h50['primary_pp'],
                confirmed_pp=h200['confirmed_pp']-h50['confirmed_pp'],
                low_pp=h200['low_pp']-h50['high_pp'],high_pp=h200['high_pp']-h50['low_pp'])


def summarize(details):
    keys={(v['step'],v['slot'],v['arm']) for v in details}
    check(len(keys)==len(details) and all((s,i) in POSITIONS and a in CONDITIONS for s,i,a in keys),
          'repeated control')
    by_step={}
    pairs={}
    for step in K:
        group=[r for r in details if r['step']==step]
        pairs[step]={name:contrast(group,other) for name,other in CONTRASTS.items()}
        by_step[str(step)]=dict(
            reached=len({v['slot'] for v in group}),strata={k:sorted({v['slot'] for v in group
                              if v['selected'] and v['stratum']==k}) for k in sorted({v['stratum'] for v in group})},
            arms={a:totals([v for v in group if v['arm']==a]) for a in CONDITIONS},paired=pairs[step])
    return dict(steps=by_step,growth=growth(pairs),
                total={a:totals([v for v in details if v['arm']==a]) for a in CONDITIONS})


def analyze(root,run,records):
    index=uniq(records)
    evidence=rows(root/'export'/run/'probe-quality.jsonl')
    details=[]
    for (link,mask,edit,_),r in zip(selection(root,run),evidence,strict=True):
        state=verify(r,link,mask,edit)
        rec=index[link['id']]
        check(all(rec[k]==link[k] for k in ('arm','step','slot','run','status','role','stratum')),
              'rating map')
        v={k:link[k] for k in ('id','arm','step','slot','status','stratum','selected','probes')}
        reasons=sorted({i['reason'] for a in r['answers'] for i in a['issues']})
        details.append(dict(**v,automatic=rec['automatic'],accepted=rec['accepted'],
                            additional=state,reasons=reasons,calibration=mask['mutant']))
    check({d['id'] for d in details}=={v['id'] for v in records if v['role']=='probe'},'omitted probe')
    _,scope,lock=binding(root,run)
    cal={}
    for k in K:
        active=[m for (s,i),m in scope.items() if s==k and m['selected']]
        cal[str(k)]=dict(n=len(active),mutant_passes_primary=sum(m['mutant']=='pass' for m in active))
    return dict(**summarize(details),reached=len(evidence),evaluated=sum(bool(r['answers']) for r in evidence),
                calls=sum(len(r['answers']) for r in evidence),elapsed_ms=sum(r['elapsed_ms'] for r in evidence),
                mask=lock,calibration=cal),details


def local(root,lab,run):
    n=0
    for link,mask,edit,_ in selection(root,run):
        raw_edits(lab,link,edit)
        n+=1
    return n
