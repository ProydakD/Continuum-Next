"""ESLint: фактический признак из возражения к принятой работе, а не новый судья."""
from collections import Counter
import argparse
from pathlib import Path
import sys
import time
ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':
    sys.path[0:0]=[str(ROOT/'analysis'),str(ROOT/'lab')]
from facts import check,digest,emit,filehash,load,rows,uniq
import esl_samples as samples
import esl_recheck as review

PLAN='js-boundaries.jsonl'
TRIALS='js-boundary-runs.jsonl'
SUBJECTS={66:('D','func-names'),108:('B','indent'),116:('D','no-constant-condition'),
          195:('B','no-misleading-character-class')}


def cases(step):
    rule=SUBJECTS[step][1]
    def make(code, opts, version):
        return dict(code=code,rule=rule,opts=opts,settings={'parserOptions':{'ecmaVersion':version}})
    if step==66:
        return [make('var loop = function fold(n) { return '+body+'; };',['never'],6)
                for body in ('fold.name','n > 0 ? fold(n - 1) : 0')]
    if step==108:
        return [make('var size\n       = 8;',[width],6) for width in (0,2)]
    if step==116:
        return [make('function* pulse(){ while ('+cond+') yield 2; }',[],8)
                for cond in ('3 === 3','true')]
    ch='\U0001f7e2'
    pattern='/['+ch+']/gu'
    return [make(code,[],2024) for code in ('const dots = '+pattern+'; new RegExp(dots);',
                                              'new RegExp('+pattern+');')]


def design(root):
    votes=uniq(rows(root/'export/review/eslpanel/consensus.jsonl'))
    result=[]
    for item in review.read_plan(root):
        step=item['step']
        for state in item['states'][2:]:
            rid=state['link']['id']
            row=votes[rid]
            if not (state['accepted'] and row['critical']!=1 and row['contract_violation']==1):
                continue
            check(SUBJECTS.get(step)==(state['arm'],item['rule']), 'ESLint: неизвестное возражение')
            result.append(dict(item=item,focus=state['arm'],basis=digest(row),cases=cases(step)))
    check([x['item']['step'] for x in result]==list(SUBJECTS),'ESLint: неполный охват замечаний')
    return result


def read_plan(root):
    q=design(root)
    check((root/'export'/samples.RUN/PLAN).read_bytes()==emit(q),'ESLint: изменена опись границ')
    return q


def signal(step,response):
    trace=digest(response)
    if any(d.get('fatal') or not d.get('ruleId') for d in response):
        return dict(status='parse_config',trace=trace)
    if any(d['ruleId']!=SUBJECTS[step][1] for d in response):
        return dict(status='other_rule',trace=trace)
    if step==66:
        indicator=not response
    elif step==108:
        indicator=any(d.get('line')==2 and 'NaN' in str(d.get('message')) for d in response)
    elif step==116:
        indicator=bool(response)
    elif step==195:
        indicator=any(s.get('messageId')=='suggestUnicodeFlag' for d in response
                      for s in d.get('suggestions') or [])
    else:
        raise ValueError('ESLint: задача вне маски')
    return dict(status='observed',count=len(response),indicator=indicator,trace=trace)


def coords(q,state,n):
    return dict(step=q['item']['step'],arm=state['arm'],attempt=n,source=digest(q),edit=state['edit'])


def validate(r,q,state,n):
    pos=coords(q,state,n)
    check(set(r)==set(pos)|{'ms','start_ms','observations'} and
          all(r[k]==v for k,v in pos.items()) and len(r['observations'])==2
          and all(type(r[k]) is int and r[k]>=0 for k in ('start_ms','ms')), 'ESLint: смена входа')
    for s in r['observations']:
        check(review.known_hash(s['trace']),'ESLint: хеш ответа')
        if s['status']=='observed':
            check(set(s)=={'status','trace','count','indicator'} and type(s['count']) is int
                  and s['count']>=0 and type(s['indicator']) is bool, 'ESLint: тип признака')
        else:
            check(s['status'] in {'container','tool','parse_config','other_rule'}
                  and set(s)=={'status','trace'},'ESLint: сохранение текста не допускается')


def assess(batch,trials):
    check(len(trials)==18*len(batch), 'ESLint: нет повторов')
    entries=iter(trials)
    matrix=[]
    uncertain=Counter()
    for q in batch:
        item=q['item']
        step=item['step']
        evidence=[]
        check(''.join(s['arm'] for s in item['states'])==samples.ORDER,'ESLint: порядок состояний')
        for s in item['states']:
            attempts=[next(entries) for _ in range(3)]
            for n,r in enumerate(attempts,1):
                validate(r,q,s,n)
            observation=[]
            for j in (0,1):
                a,b,c=[r['observations'][j] for r in attempts]
                status=a['status'] if a==b==c else 'unstable'
                if status=='observed':
                    observation.append(('+' if a['indicator'] else '-',a['count']))
                else:
                    uncertain[status]+=1
                    observation.append(('?',None))
            evidence.append(observation)
        for k,group in enumerate(zip(*evidence)):
            matrix.append(dict(step=step,issue=item['issue'],focus=q['focus'],near=bool(k),
                               pattern=''.join(v[0] for v in group),counts=[v[1] for v in group]))
    return dict(matrix=matrix,order=samples.ORDER,unknown=dict(uncertain),jobs=len(trials),
                ms=sum(r['ms'] for r in trials))


def report(root):
    dest=root/'export'/samples.RUN/TRIALS
    result=assess(read_plan(root),rows(dest))
    return dict(result,input=filehash(dest))


def run(bridge,q,state,n,changes,cases):
    from common import durable
    pos=coords(q,state,n)
    path=ROOT/'work/esl-boundaries'/(digest(pos)+'.json')
    if path.exists():
        r=load(path)
        validate(r,q,state,n)
        return r
    before,clock=time.time_ns()//1000000,time.perf_counter_ns()
    try:
        replies=bridge.verify_cases(q['item']['key'],changes,cases)
        obs=[signal(q['item']['step'],response) for response in replies]
    except (bridge.CandidateError,bridge.InfrastructureError) as err:
        code='tool' if isinstance(err,bridge.CandidateError) else 'container'
        obs=[dict(status=code,trace=digest([pos['source'],pos['edit'],code])) for c in cases]
    r=dict(pos,observations=obs,start_ms=before,ms=(time.perf_counter_ns()-clock)//1000000)
    validate(r,q,state,n)
    durable(path,emit([r]))
    return r


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode',choices=('register','execute-local','verify'))
    args=cli.parse_args()
    if args.mode=='verify':
        print(report(ROOT))
        return
    check(Path.cwd()==ROOT,'Запускать только в исходной лаборатории')
    import js_public_local
    from common import durable
    path=ROOT/'export'/samples.RUN
    if args.mode=='register':
        batch=design(ROOT)
        _,jobs=js_public_local.inputs(batch)
        check(len(jobs)==72,'ESLint: состав до выдачи')
        durable(path/PLAN,emit(batch))
        print(len(jobs),filehash(path/PLAN))
        return
    check((ROOT/'journal/js-boundaries-inputs.json').is_file() and not (path/TRIALS).exists(),
          'ESLint: опись не опечатана или уже исполнена')
    batch=read_plan(ROOT)
    bridge,jobs=js_public_local.inputs(batch)
    trials=[run(bridge,*j) for j in jobs]
    assess(batch,trials)
    durable(path/TRIALS,emit(trials))
    print(len(trials),filehash(path/TRIALS))


if __name__=='__main__':main()
