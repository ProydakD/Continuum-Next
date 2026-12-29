"""Ограниченные поведенческие свидетельства по претензиям судей разработки. Не оценка успеха."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import random
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':sys.path.insert(0,str(ROOT/'analysis'))
from facts import check,data,digest,emit,filehash,load,parse,rows,sha,uniq

PROLOGUE="""import sys, json, itertools
sys.path.insert(0,'.')
import streams as s
class Entrance:
    def __init__(self):
        self.base=iter([1,2,3])
        self.pulls=0
    def __iter__(self):
        head=next(self.base)
        self.pulls+=1
        return itertools.chain([head],self.base)
def reject(func):
    try:
        func()
    except ValueError:return 1
    return 0
"""
SNIPPETS={
4:"""
source=Entrance()
head,tail=s.spy(source,0,replay=True)
observe=[source.pulls,len(head)]
""",
7:"""
a,b={1},frozenset({1})
got=list(s.unique_everseen([a,b],capacity=1))
observe=[len(got),int(bool(got) and got[0] is a)]
""",
19:"""
from unittest.mock import ANY
a,b=Entrance(),Entrance()
blocked=reject(lambda:list(s.split_into(a,b,excess=ANY)))
observe=[blocked,a.pulls,b.pulls]
""",
22:"""
class Both:
    def __eq__(self,other): return type(other) is str and other=='both'
    def __hash__(self): return hash('both')
blocked=reject(lambda:list(s.split_at([1,0,2],lambda x:x==0,keep_separator=Both())))
observe=[blocked]
""",
24:"""
a=Entrance()
blocked=reject(lambda:list(s.strip(a,lambda _:False,left=None,right=-1)))
observe=[blocked,a.pulls]
""",
25:"""
original=s._marker
visible=int(s.first_true([],original) is original)
import inspect
has_factory='default_factory' in inspect.signature(s.first_true).parameters
blocked=reject(lambda:s.first_true([],original,default_factory=lambda:5)) if has_factory else -1
observe=[visible,blocked]
"""}
EXPECTED={4:[0,0],7:[1,1],19:[1,0,0],22:[1],24:[1,0],25:[1,1]}
STYLE={4:'eager_touch',7:'mixed_equality',19:'unusual_policy',22:'non_string_both',
       24:'premature_consumption',25:'private_sentinel'}


def test_script(step):
    return PROLOGUE+SNIPPETS[step]+'\nprint(json.dumps(observe))\n'


def sample(root):
    p=root/'export/review/devpanel'
    master=uniq(rows(p/'consensus.jsonl'))
    votes=[uniq(rows(p/f'{name}.jsonl')) for name in ('one','two','third')]
    first=uniq(rows(root/'export/dev1/primary.jsonl'))
    plan=rows(root/'reg/dev1/plan.jsonl')
    chosen={}
    evidence=set()
    positives=0
    for v in plan:
        rid=v['id']
        chosen_vote=master[rid]
        markers=[z.get(chosen_vote['alias'],{}).get('contract_violation') for z in votes]
        if 1 in markers:
            evidence.add((v['step'],v['slot']))
            positives+=1
        if not v['slot'] and v['step'] in EXPECTED:
            chosen[rid]=dict(step=v['step'],category='participant',key=rid,
                content=first[rid]['artifacts']['streams.py'],votes=markers,final=chosen_vote['contract_violation'])
    check(positives==17 and evidence=={(s,0) for s in EXPECTED},'different dispute set')
    checks=[]
    for step in sorted(EXPECTED):
        for kind in (['reference','alternative']+(['visible'] if step in (22,25) else [])):
            checks.append(dict(step=step,category=kind,key=f'{step:03}-{kind}'))
    return first,chosen,checks


def collect(root,lab):
    first,chosen,checks=sample(root)
    cases={}
    for x in list(chosen.values())+checks:
        if x['category']=='participant':
            path=lab/first[x['key']]['source']/'streams.py'
            check(filehash(path)==x['content'],'changed first answer')
        else:
            path=lab/'private/oracle/cases'/f"{x['step']:03}-0"/x['category']/'streams.py'
            x['content']=filehash(path)
        key=x['key']
        check(path.resolve()==path and path.is_relative_to(lab) and key not in cases,'invalid local input')
        signature=sha(test_script(x['step']).encode())
        cases[key]=(dict(**x,test=signature),path)
    return cases


def extract(root):
    out=root/'export/dev1/disputed-behavior.jsonl'
    check(not out.exists(),'already done')
    loc=root/'work/development-disputes'
    loc.mkdir(exist_ok=True)
    frozen=load(root/'journal/dev-behavior.json')['frozen_files']
    check(all(filehash(root/name)==expected for name,expected in frozen.items()),'new interpretation version')
    engine=root/'reg/dev1/engine'
    sys.path.insert(0,str(engine))
    import box
    check(Path(box.__file__).resolve()==engine/'box.py' and
          box.IMAGE==load(root/'reg/versions.json')['engine'],'different runtime')
    choices=list(collect(root,root).values())
    random.Random(274200).shuffle(choices)
    answers=[]
    for x,path in choices:
        files={'streams.py':path.read_bytes().decode(),'extra.py':test_script(x['step'])}
        checks=[]
        for repeat in (1,2):
            target=loc/(digest([x,repeat])+'.json')
            if target.is_file():
                result=load(target)
            else:
                start=time.time_ns()//1_000_000
                r=box.run(files,'extra.py')
                vector=None
                state='timeout' if r['timeout'] else 'runtime' if r['rc'] else 'ok'
                if state=='ok':
                    observed=parse(r['log'])
                    check(type(observed) is list and len(observed)==len(EXPECTED[x['step']]) and
                          all(type(z) is int and -1<=z<=4 for z in observed),'non-measurement response')
                    vector=observed
                result=dict(repeat=repeat,start=start,wall_ns=r['wall_ns'],input=r['input_sha256'],
                        exit=r['rc'],state=state,observation=vector,output=sha(r['log'].encode()))
                with target.open('xb') as f:f.write(data(result)+b'\n')
            check(result['repeat']==repeat and
                  result['input']==digest(dict(files=files,entry='extra.py',stdin='')),'input identity')
            checks.append(result)
        answers.append(dict(**x,executions=checks))
        if len(answers)%10==0:print('pairs',len(answers),flush=True)
    with out.open('xb') as f:f.write(emit(answers))


def classify(x):
    first,second=x['executions']
    check(first['input']==second['input'] and first['repeat']==1 and second['repeat']==2,'wrong repeat')
    if not all(first[k]==second[k] for k in ('exit','state','observation','output')):return 'unstable'
    if first['state']!='ok':return 'error'
    observation=first['observation']
    check(sha((json.dumps(observation)+'\n').encode())==first['output'] and first['exit']==0,'altered output')
    target=EXPECTED[x['step']]
    if x['category']=='visible' and x['step']==25:target=[1,-1]
    return 'as_expected' if observation==target else 'different'


def report(root):
    first,chosen,checks=sample(root)
    table=uniq(rows(root/'export/dev1/disputed-behavior.jsonl'),'key')
    plan={x['key']:x for x in list(chosen.values())+checks}
    check(table.keys()==plan.keys(),'missing developmental test')
    pinned=uniq(rows(root/'export/dev1/behavior-plan.jsonl'),'key')
    check(pinned.keys()==table.keys() and all({k:v for k,v in x.items() if k!='executions'}==pinned[tag]
                 for tag,x in table.items()),'planned challenge inputs changed')
    cases={}
    spent=0
    for step in EXPECTED:
        results=Counter()
        controls={}
        for key,x in table.items():
            if x['step']!=step:continue
            check(all(x[k]==v for k,v in plan[key].items()) and x['test']==sha(test_script(step).encode()),
                  'different participants or tests')
            outcome=classify(x)
            spent+=sum(r['wall_ns'] for r in x['executions'])
            if x['category']=='participant':
                results['n']+=1
                results[outcome]+=1
                results['any_vote']+=int(1 in x['votes'])
                results['confirmed']+=int(x['final']==1)
                results['objection_observed']+=int(1 in x['votes'] and outcome=='different')
                results['confirmed_observed']+=int(x['final']==1 and outcome=='different')
                results['other_cases']+=int(1 not in x['votes'] and outcome=='different')
            else:controls[x['category']]=dict(outcome=outcome,observed=x['executions'][0]['observation'])
        cases[step]=dict(code=STYLE[step],expectation=EXPECTED[step],participants=dict(results),controls=controls)
    check(sum(v['participants']['n'] for v in cases.values())==len(chosen),'unaccounted test')
    return dict(cases=cases,total=len(chosen),controls=len(checks),executions=len(table)*2,ns=spent)


def local(root,lab):
    source=collect(root,lab)
    for r in rows(root/'export/dev1/disputed-behavior.jsonl'):
        x,path=source[r['key']]
        check({k:v for k,v in r.items() if k!='executions'}==x,'wrong local witness')
        payload=dict(files={'streams.py':path.read_bytes().decode(),'extra.py':test_script(x['step'])},
                      entry='extra.py',stdin='')
        for trial in r['executions']:
            check(trial['input']==digest(payload) and
                trial==load(lab/'work/development-disputes'/(digest([x,trial['repeat']])+'.json')),'wrong receipt')
    return len(source)*2


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('stage',choices=['prepare','execute','score','local'])
    args=parser.parse_args()
    base=ROOT/'export/dev1'
    if args.stage in ('prepare','execute'):
        check(sys.flags.isolated and sys.flags.dont_write_bytecode and sys.flags.utf8_mode,'use -IB -X utf8')
        check(Path.cwd()==ROOT and (ROOT/'private/oracle/cases').is_dir(),'local lab')
        p=emit(x for x,_ in collect(ROOT,ROOT).values())
        target=base/'behavior-plan.jsonl'
        if args.stage=='prepare':
            with target.open('xb') as f:f.write(p)
            print('planned inputs',len(p.splitlines()),sha(p))
            return
        check(p==target.read_bytes(),'preselected inputs')
        extract(ROOT)
    if args.stage=='local':print('local checks',local(ROOT,ROOT))
    result=report(ROOT)
    for t,b in result['cases'].items():
        print(t,b['participants'],{k:v['observed'] for k,v in b['controls'].items()})
    print('executions',result['executions'],digest(result))


if __name__=='__main__':main()
