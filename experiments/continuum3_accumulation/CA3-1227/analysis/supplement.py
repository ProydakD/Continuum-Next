"""Вторичные предметные проверки, не подмена зарегистрированного балла."""
from collections import Counter, defaultdict
import re
from facts import check,digest,filehash,load,rows,sha,uniq

ROLES={'hist02':'sensitivity_p02','hist05':'sensitivity_p05'}
SQL=('activation','retained','rejection','scope')
EXACT='exact_fix'
HEX=re.compile('[a-f0-9]{64}')


def binding(root,run):
    role=root/'roles'/ROLES[run]
    gate=load(root/'journal'/('secondary-'+run+'.json'))['frozen_files']
    for k,h in gate.items():
        check(filehash(root/k)==h,'changed secondary contract '+k)
    cards={x['step']:x for x in rows(root/'export'/run/'cards.jsonl') if not x['slot']}
    check(len(cards)==200,'no historical cohort')
    if run=='hist02':
        lock=role/'secondary.lock.json'
        masks=defaultdict(list)
        for mask in rows(role/'mask.jsonl'):masks[mask['step']].append(mask)
        check(set(masks)==set(cards),'SQL coverage')
        focus={}
        for assignment in load(role/'explain.sealed.json')['items']:
            linked={k:assignment[k] for k in ('script','judge','size')}
            check(focus.setdefault(assignment['step'],linked)==linked,'ambiguous focus')

        check(len(focus)==6,'SQL focus')
        for s,panels in masks.items():
            expected=['pairs'] if s%4==1 else ['pairs','additional']
            check([p['panel'] for p in panels]==expected,'wrong SQL panels')
    else:
        lock=role/'mask.json'
        masks=uniq(load(lock)['selected'],'step')
        check(all(s%4==1 and s in cards and v['key_sha']==sha(cards[s]['key'].encode()) for s,v in masks.items()),
              'invalid JS sample')
        focus={}
    check('roles/'+role.name+'/'+lock.name in gate and 'roles/'+role.name+'/SHA256SUMS' in gate,'missing anchor')
    return cards,masks,focus,filehash(lock)


def targets(check_):
    names=[check_['use']] if check_['use'] in SQL else []
    if names and check_['reference']=='fixed':names.append(EXACT)
    return names


def opportunities(run,mask):
    if run=='hist05':return ['strict']+(['assertions_only'] if mask['assertions_only'] else [])
    kinds={k for group in mask for c in group['checks'] for k in targets(c)}
    return [k for k in (*SQL,EXACT) if k in kinds]


def inputs(run,card,issued,p,lock):
    t=p['step']
    check(card['step']==t and not card['slot'] and card['visible']==issued['visible'] and
          all(card[k]==p[k] for k in ('judge','task','snapshot')),'wrong candidate')
    return dict(id=p['id'],run=run,arm=p['arm'],role=p['role'],step=t,status=issued['judgment']['status'],
                response=issued['response_sha256'],proposal=issued['artifacts']['patch.diff'],
                changes=issued['artifacts']['changes.json'],task=card['task'],judge=card['judge'],
                visible=card['visible'],snapshot=card['snapshot'],lock=lock)


def sql_check(r,mask,edit,link):
    check(r['step']==link['step'] and r['edit']==edit and r['judge']==link['judge'] and
          r['report_sha']==link['lock'],'SQL result binding')
    pools=defaultdict(list)
    for result,spec in zip(r['panels'],mask,strict=True):
        check(result['panel']==spec['panel'] and result['script']==spec['script'] and
              len(result['evidence'])==2 and all(u is None or HEX.fullmatch(u) for u in result['evidence']),
              'SQL proof')
        expected=[x for x in spec['checks'] if targets(x)]
        missing=not result['stable'] or (not result['checks'] and result['technical'])
        if missing:
            check(not result['checks'] and result['technical'],'invalid unstable SQL status')
            for x in expected:
                for kind in targets(x):pools[kind].append('technical')
            continue
        for c,x in zip(result['checks'],expected,strict=True):
            check(all(c[k]==x[k] for k in ('index','group','use')) and c['exact_fix']==(x['reference']=='fixed') and
                  c['state'] in ('technical','match','dialect_change' if x['use']=='scope' else 'different'),
                  'SQL item mismatch')
            for kind in targets(x):pools[kind].append(c['state'])
        check(result['technical']==any(c['state']=='technical' for c in result['checks']),'technical flag')
    check(set(opportunities('hist02',mask))==set(pools),'SQL missing items')
    return {k:('different' if any(t in ('different','dialect_change') for t in values) else
               'unknown' if 'technical' in values else 'match') for k,values in pools.items()}


def js_check(answers,mask,link):
    check(len(answers)==2,'JS confirmation')
    for answer in answers:
        check(answer['mask']==link['lock'] and answer['step']==link['step'] and
              answer['probes']==mask['probes'] and answer['assertions_only']==mask['assertions_only'] and
              answer['status'] in ('technical','pass','fail','review') and answer['total']>0 and
              (answer['status']=='technical' or HEX.fullmatch(answer['observed'])),'changed JS mask')
        issues=Counter(q['status'] for q in answer['issues'])
        check(set(issues)<={'technical','fail','review'} and
              next((k for k in ('technical','fail','review') if issues[k]),'pass')==answer['status'],
              'JS issues disagree')
    one,two=answers
    status=one['status'] if one==two else 'unstable'
    return {k:{'pass':'match','fail':'different'}.get(status,'unknown') for k in opportunities('hist05',mask)}


def verify(row,link,mask,focus,edit):
    check(row['source']==link and row['edit']==edit and row['link']==digest({k:v for k,v in row.items() if k!='link'})
          and type(row['elapsed_ms'])==int and row['elapsed_ms']>=0,'wrong secondary evidence')
    expected=link['status'] in ('judged','refused')
    check((row['result'] is not None)==expected,'wrong execution status')
    if not expected:
        check(row['focus'] is None and not row['calls'],'incomplete solution was executed')
        return dict.fromkeys(opportunities(link['run'],mask),'not_submitted')
    if link['run']=='hist05':
        check(row['focus'] is None and row['calls']==2,'JS scope')
        return js_check(row['result'],mask,link)
    check(row['calls']==2*(len(mask)+int(focus is not None)),'SQL rerun count')
    if focus:
        extra=row['focus']
        check(extra['step']==link['step'] and extra['edit']==edit and extra['script']==focus['script']
              and extra['judge']==focus['judge']==link['judge'] and extra['report_sha']==link['lock'] and
              bool(extra['stable'])==(extra['observed'] is not None) and
              (not extra['stable'] or len(extra['observed'])==focus['size']),'SQL focus response mismatch')
    else:check(row['focus'] is None,'unplanned focus')
    return sql_check(row['result'],mask,edit,link)


def rates(rows_):
    result={k:sum(r['state']==k for r in rows_) for k in ('not_submitted','unknown','different','match')}
    check(sum(result.values())==len(rows_),'secondary out of range')
    return dict(n=len(rows_),submitted=len(rows_)-result['not_submitted'],
                clear=result['different']+result['match'],**result)


def compare(block):
    output={}
    for control in 'ABC':
        left={r['step']:r for r in block if r['arm']=='D'}
        right={r['step']:r for r in block if r['arm']==control}
        pairs=[(left[i],right[i]) for i in sorted(left.keys()&right.keys())]
        count={}
        for name,group in [('all_pairs',pairs),
                           ('both_accepted',[(a,b) for a,b in pairs if a['accepted'] and b['accepted']])]:
            tally=Counter()
            for a,b in group:
                x,y=a['state'],b['state']
                if 'not_submitted' in (x,y):tally['incomplete']+=1
                elif 'unknown' in (x,y):tally['unknown']+=1
                elif x==y:tally[x]+=1
                else:tally['D_only_match' if x=='match' else 'control_only_match']+=1
            count[name]=dict(n=len(group),**{k:tally[k] for k in
                ('incomplete','unknown','match','different','D_only_match','control_only_match')})
        output['D-'+control]=count
    return output


def summary(run,details):
    buckets=defaultdict(list)
    for r in details:
        bands=[r['role']]
        if r['role']=='main' and run=='hist02':
            bands.append('systematic50' if r['step']%4==1 else 'other150')
        for label in bands:buckets[label,r['kind']].append(r)
    result=[]
    for (band,kind),items in sorted(buckets.items()):
        arms={}
        for a in ('A','B','C','D','D10'):
            these=[r for r in items if r['arm']==a]
            if not these:continue
            check(len(these)==len({r['step'] for r in these}),'repeated observation')
            arms[a]=dict(all=rates(these),accepted=rates([r for r in these if r['accepted']]))
        result.append(dict(band=band,kind=kind,arms=arms,paired={} if band=='rebuild' else compare(items)))
    return result


def selection(root,run):
    directory=root/'export'/run
    check((root/'journal'/(run+'-closed.json')).is_file() and
          filehash(directory/'primary.jsonl')==load(directory/'attestation.json')['prefix_sha256'],
          'closed first submission set required')
    cards,masks,focus,lock=binding(root,run)
    primary=uniq(rows(directory/'primary.jsonl'))
    similar=uniq(rows(directory/'similarity.jsonl'))
    check(set(primary)==set(similar),'incomplete patch map')
    for p in rows(root/'reg'/run/'plan.jsonl'):
        rid=p['id']
        s=p['step']
        if rid not in primary or p['slot'] or s not in masks:continue
        issued=primary[rid]
        check(issued['source']==f"raw/{run}/packets/{rid[:20]}",'invalid path')
        link=inputs(run,cards[s],issued,p,lock)
        check(link['proposal']==similar[rid]['sha256'],'changed proposal')
        yield link,masks[s],focus.get(s),digest(similar[rid]['touched']),cards[s]['key']


def analyze(root,run,records):
    index=uniq(records)
    directory=root/'export'/run
    evidence=rows(directory/'secondary.jsonl')
    details=[]
    case_notes=[]
    for (link,mask,focus,edit,_),r in zip(selection(root,run),evidence,strict=True):
        outcome=verify(r,link,mask,focus,edit)
        rid=link['id']
        initial=index[rid]
        check(all(initial[k]==link[k] for k in ('arm','role','step','run','status')),'rating map')
        facts=dict(id=rid,arm=link['arm'],role=link['role'],step=link['step'],
                   status=link['status'],automatic=initial['automatic'],accepted=initial['accepted'])
        for kind,state in outcome.items():
            details.append(dict(**facts,kind=kind,state=state))
        if r['focus']:case_notes.append(dict(**facts,focus=r['focus']))
    return dict(eligible_rows=len(evidence),evaluated=sum(bool(r['calls']) for r in evidence),
                containers=sum(r['calls'] for r in evidence),elapsed_ms=sum(r['elapsed_ms'] for r in evidence),
                unique_acceptances=sum(index[r['source']['id']]['accepted'] for r in evidence),
                repeat_unstable=sum((r['result'][0]!=r['result'][1] if run=='hist05'
                                    else any(not f['stable'] for f in r['result']['panels']))
                                    for r in evidence if r['calls']),
                summary=summary(run,details),focus=case_notes),details


def raw_edits(lab,link,edit):
    path=lab/'raw'/link['run']/'packets'/link['id'][:20]
    check(path.resolve()==path and filehash(path/'changes.json')==link['changes'] and
          filehash(path/'patch.diff')==link['proposal'] and digest(load(path/'response.json'))==link['response'],
          'source mismatch')
    edits={name:value.encode() for name,value in load(path/'changes.json').items()}
    check(digest({name:sha(content) for name,content in edits.items()})==edit,'source bytes differ')
    return edits


def local(root,lab,run):
    n=0
    for link,mask,focus,edit,_ in selection(root,run):
        raw_edits(lab,link,edit)
        n+=1
    return n
