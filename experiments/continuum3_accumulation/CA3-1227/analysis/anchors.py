"""Парный контроль связей: неизменность файлов и воспроизводимость поведенческого различения."""
from __future__ import annotations

import argparse
from collections import Counter,defaultdict
import difflib
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':sys.path.insert(0,str(ROOT/'analysis'))
from facts import check,data,digest,emit,filehash,load,rows,sha,uniq
from compatibility import coordinate,score_controls,assess_repeat
from retention import ledger,save_once

SKIPS={'not_eligible','missing_path','empty_match','ambiguous','not_found',
       'ambiguous_origin','unchanged','overlap','different_order','limit'}
ORDER=('not_eligible','missing_path','empty_match','ambiguous','not_found','ambiguous_origin',
       'unchanged','overlap','different_order','limit','transferred')


def relocate(reference,negative,later):
    a=reference.splitlines(True)
    b=negative.splitlines(True)
    c=later.splitlines(True)
    groups=difflib.SequenceMatcher(a=a,b=b,autojunk=False).get_grouped_opcodes(2)
    patches=[]
    for group in groups:
        old=a[group[0][1]:group[-1][2]]
        replacement=b[group[0][3]:group[-1][4]]
        if not old:return None,'empty_match'
        hits=[i for i in range(len(c)-len(old)+1) if c[i]==old[0] and c[i:i+len(old)]==old]
        if not hits:return None,'not_found'
        if len(hits)!=1:return None,'ambiguous'
        start=hits[0]
        if patches and start<patches[-1][0]:return None,'different_order'
        if patches and start<patches[-1][1]:return None,'overlap'
        patches.append((start,start+len(old),replacement))
    if not patches:return None,'unchanged'
    for i,j,payload in reversed(patches):c[i:j]=payload
    result=b''.join(c)
    if result==later:return None,'unchanged'
    return result,'transferred'


def project(files,record,read):
    edits={}
    for name,(plus,minus) in sorted(files.items()):
        check(plus!=minus,'identical variant')
        actual,why=relocate(plus,minus,plus)
        if why=='ambiguous':return {},'ambiguous_origin'
        if why=='empty_match':return {},why
        check(actual==minus and why=='transferred','failure on known control')
        if name not in record['files']:return {},'missing_path'
        edited,reason=relocate(plus,minus,read(record['files'][name]))
        if reason!='transferred':return {},reason
        if len(edited)>1_000_000:return {},'limit'
        edits[name]=edited
    check(edits,'empty projection')
    if sum(map(len,edits.values()))>8*1024*1024:return {},'limit'
    return edits,'transferred'


def provenance(root,prior):
    hashes={}
    for kind,expected in [('reference',1),('wrong',0)]:
        path=root/'evidence/witness-p02-bridge1'/f"{prior['step']:03}-{kind}.json"
        proof=load(path)
        v=proof['trial']
        check(proof['ok'] and v['id']==prior['key'] and v['judge']==prior['judge'] and
              v['step']==prior['step'] and v['variant']==kind and proof['assessment']['success']==expected
              and proof['assessment']['evidence']['stable'] and proof['assessment']['evidence']['attempts']==3,
              'wrong earlier witness')
        hashes[kind]=v['edit']
    check(hashes['reference']!=hashes['wrong'],'identical controls')
    return hashes


def reference_edits(root,prior,bridge,helper,store):
    from witness import arm_changes
    expected=provenance(root,prior)
    choices=arm_changes('p02',helper,store,prior['key'])
    for k,h in expected.items():
        check(digest({name:sha(content) for name,content in choices[k].items()})==h,'wrong control inputs')
    first=bridge.visible(prior['key'])
    plus,minus=choices['reference'],choices['wrong']
    changes={}
    for name in sorted(plus.keys()|minus.keys()):
        pair=(plus.get(name,first[name]),minus.get(name,first[name]))
        if pair[0]!=pair[1]:changes[name]=pair
    return changes


def compare_files(early,accepted,late):
    same=changed=absent=0
    for p in accepted:
        if p not in late:absent+=1
        elif early[p]==late[p]:same+=1
        else:changed+=1
    return dict(same=same,changed=changed,absent=absent,all_same=(same==len(accepted)))


def stage_key(a):
    # Состояние после a; максимальный предок в этой истории раньше 200.
    return (a+1,0) if a<200 else (200,1)


def items(root,execute=None):
    """Только уже подготовленные срезы и эталоны. Не читаем исполнительскую историю."""
    from check_previous import kit,material,lists,locked_evaluate
    from witness import resolved
    bridge,_=kit()
    original,helper=resolved('p02')
    check(bridge is original,'different bridge')
    records,cards=lists()
    fixed=rows(root/'export/hist02/compatibility-gate.jsonl')
    cache={}
    db=helper.bench.Store()
    try:
        for i,edge in enumerate(fixed):
            t,s=pos=coordinate(edge)
            a=edge['source']
            base=stage_key(a)
            prior=cards[a,0]
            m1=material(bridge,prior,cards[base],records[base])
            m2=material(bridge,prior,cards[pos],records[pos])
            _,early,scripts,n=m1
            _,late,other,n2=m2
            signature=digest({k:sha(v) for k,v in scripts.items()})
            check(scripts==other and n==n2 and edge['controls']['parent']['test']==signature,
                  'not the same test')
            if a not in cache:cache[a]=reference_edits(root,prior,bridge,helper,db)
            edits,why=({},'not_eligible') if not edge['eligible'] else project(cache[a],late,bridge.read)
            inputs=dict(step=t,slot=s,earlier=a,early_view=cards[base]['visible'],target=cards[pos]['visible'],
                        test=signature,checks=n,eligible=edge['eligible'],transfer=why,
                        projection=digest({k:sha(v) for k,v in edits.items()}) if edits else None)
            if execute is not None:
                def run(state,delta):
                    address=digest([signature,digest(state['files']),digest({k:sha(v) for k,v in delta.items()}),
                                    digest({k:v for k,v in state.items() if k!='files'})])
                    return locked_evaluate(execute/(address+'.json'),bridge,state,scripts,n,delta)
                positive=run(early,{})
                negative=run(late,edits) if edits else None
                yield dict(**inputs,positive=positive,negative=negative)
                if (i+1)%12==0:print('paired checks',i+1,flush=True)
            else:yield inputs
    finally:
        db.close()


def local(root,lab):
    # Использовать локальные материалы только из данной изолированной лаборатории при проверке проекции.
    path=root/'export/hist02/behavior-inputs.jsonl'
    check(path.read_bytes()==(lab/'export/hist02/behavior-inputs.jsonl').read_bytes(),'local input drift')
    seen=set()
    for e in rows(root/'export/hist02/behavior-checks.jsonl'):
        seen.update(r['digest'] for r in [e['positive'],e['negative']] if r)
    originals={}
    for file in (lab/'work/behavior-control').glob('*.json'):
        proof=load(file)
        check(proof['digest']==digest({k:v for k,v in proof.items() if k!='digest'}),'control receipt drift')
        originals[proof['digest']]=file
    check(seen==originals.keys(),'receipt coverage mismatch')
    return dict(edges=len(rows(path)),expected_receipts=len(seen))


def classify_result(e):
    positive=e['positive']['state']
    negative=e['negative']['state'] if e['negative'] else None
    if not e['eligible']:return 'not_eligible'
    if positive!='passes':return 'not_confirmed_at_source'
    if not negative:return 'not_transferable'
    if negative=='mismatch':return 'discriminates'
    if negative=='passes':return 'does_not_discriminate'
    return 'cannot_classify'


def score(root):
    path=root/'export/hist02'
    inputs=rows(path/'behavior-inputs.jsonl')
    actual=rows(path/'behavior-checks.jsonl')
    prior=rows(path/'compatibility-gate.jsonl')
    check(len(actual)==len(prior)==len(inputs)==132,'not all source edges')
    check(emit(inputs)==emit({k:v for k,v in e.items() if k not in ('positive','negative')} for e in actual),
          'control recipe changed')
    check(filehash(path/'behavior-inputs.jsonl')==
          load(root/'journal/behavior-frozen.json')['frozen_files']['export/hist02/behavior-inputs.jsonl'],
          'unlocked negative selection')
    score_controls(root)
    cards,maps,refs=ledger(root,'hist02')
    cards={coordinate(v):v for v in cards}
    by=defaultdict(Counter)
    sources=defaultdict(set)
    direct=defaultdict(set)
    receipts={}
    detail=[]
    for e,edge in zip(actual,prior,strict=True):
        t,s=pos=coordinate(e)
        a=e['earlier']
        origin=stage_key(a)
        check(e['eligible'] is edge['eligible'] and coordinate(edge)==pos and edge['source']==a and
              e['early_view']==cards[origin]['visible'] and e['target']==cards[pos]['visible'] and
              e['test']==edge['controls']['parent']['test'] and e['checks']==edge['controls']['parent']['n'],
              'edge changed')
        provenance(root,cards[a,0])
        check((e['transfer'] in ORDER) and (e['transfer']=='not_eligible')==(not e['eligible']) and
              (e['transfer']=='transferred')==bool(e['projection'])==bool(e['negative']),'missing control')
        assess_repeat(e['positive'],e['early_view'],digest({}))
        if e['negative']:assess_repeat(e['negative'],e['target'],e['projection'])
        for receipt in (e['positive'],e['negative']):
            if receipt:
                check(receipt['n']==e['checks'] and receipt['test']==e['test'],'different tests')
                receipts[receipt['digest']]=receipt
        old=edge['old']
        role='probe' if s else 'main'
        level=role+(':old' if old else ':recent')
        original=compare_files(maps[origin],refs[a],maps[pos])
        accepted=compare_files(refs[a],refs[a],maps[pos])
        state=classify_result(e)
        confirmed=e['eligible'] and e['positive']['state']=='passes'
        discriminates=state=='discriminates'
        detail.append(dict(step=t,slot=s,source=a,stratum=edge['stratum'],old=old,source_transition=original,
             reference=accepted,current=e['eligible'],early=e['positive']['state'],both=confirmed,
             transfer=e['transfer'],negative=e['negative']['state'] if e['negative'] else None,result=state))
        for group in ('all','old' if old else 'recent',role,level,role+':'+edge['stratum']):
            c=by[group]
            sources[group].add(a)
            if discriminates:direct[group].add(a)
            c.update(links=1,eligible=int(e['eligible']),confirmed=int(confirmed),source_same=int(original['all_same']),
                     post_same=int(accepted['all_same']),missing=int(original['absent']>0),
                     changed_confirmed=int(bool(original['changed']) and confirmed),
                     missing_confirmed=int(bool(original['absent']) and confirmed),
                     changed_discriminates=int(bool(original['changed']) and discriminates),
                     missing_discriminates=int(bool(original['absent']) and discriminates),
                     confirmed_not_identical=int(confirmed and not original['all_same']),
                     discriminates_not_identical=int(discriminates and not original['all_same']))
            c['source:'+e['positive']['state']]+=1
            c['projection:'+e['transfer']]+=1
            c['outcome:'+state]+=1
            if e['negative']:c['negative:'+e['negative']['state']]+=1
    for k,v in by.items():
        v.update(unique_earlier=len(sources[k]),unique_discriminating=len(direct[k]))
    return dict(by_group=dict(by),cases=detail,checks=len(receipts),
                trials=sum(len(r['trial']) for r in receipts.values()),
                ms=sum(r['elapsed_ms'] for r in receipts.values()))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=['prepare','execute','score','local'])
    args=parser.parse_args()
    base=ROOT/'export/hist02'
    if args.stage in ('prepare','execute','local'):
        check(sys.flags.isolated and sys.flags.dont_write_bytecode and sys.flags.utf8_mode,'use -IB -X utf8')
        check(Path.cwd()==ROOT and (ROOT/'private/locked-hist02').is_dir(),'local lab')
        projection=list(items(ROOT))
        print('control coverage',len(projection),Counter(e['transfer'] for e in projection),flush=True)
        if args.stage=='prepare':
            save_once(base/'behavior-inputs.jsonl',projection)
            return
        lock=load(ROOT/'journal/behavior-frozen.json')['frozen_files']
        check(lock['analysis/anchors.py']==filehash(__file__) and
              lock['export/hist02/behavior-inputs.jsonl']==sha(emit(projection))==
              filehash(base/'behavior-inputs.jsonl'),'unregistered controls')
        if args.stage=='execute':
            output=ROOT/'work/behavior-control'
            output.mkdir(exist_ok=True)
            result=list(items(ROOT,output))
            save_once(base/'behavior-checks.jsonl',result)
        else:
            local(ROOT,ROOT)
    result=score(ROOT)
    print(result['by_group']['all'],result['checks'],result['trials'],digest(result))


if __name__=='__main__':main()
