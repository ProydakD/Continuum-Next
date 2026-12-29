"""Позиционные сравнения двух крайних пар. Детерминированный переносимый пересчёт."""
from collections import Counter, defaultdict
from itertools import combinations, product
import re
from facts import check, digest, filehash, load, rows
from public_scoring import inputs, classify

HEX=re.compile(r'[a-f0-9]{64}')
BASE='export/hist02/'
REG=BASE+'boundary-spec.jsonl'
RAW=BASE+'boundary-trials.jsonl'
DIM={74:('table','columns','values','space_columns','space_values','space_equals','terminator'),
     167:('names','datetime','omit_null','default_parentheses','update_parentheses','terminator')}
LANDMARKS={74:{'primary_2':'0000000','complaint_2':'1111111'},
           167:{'primary_1':'000110','primary_2':'100000','complaint_1':'211111'}}
TYPES=('AssertionError','IndexError','SyntaxError','TypeError','ValueError','KeyError','NameError',
       'AttributeError','ImportError','ModuleNotFoundError','RuntimeError','RecursionError','LookupError',
       'NotImplementedError','other')
PHASES=('import','init','positive','negative','complaint')
UNRESOLVED={'unavailable','unstable'}
BATCH=16


def coordinates(topic):
    sizes=[3 if label=='names' else 2 for label in DIM[topic]]
    return [''.join(map(str,indices)) for indices in product(*(range(n) for n in sizes))]


def selected(root):
    extracted={}
    for job in inputs(root):
        if (job['step'],job['earlier'],job['mode']) in (
            (74,74,'complaint'),(167,167,'complaint'),(196,167,'preserved'),
            (24,24,'complaint'),(27,24,'preserved')):
            key=(job['step'],job['arm'])
            check(key not in extracted,'duplicate submission')
            extracted[key]=job
    wanted={(step,a) for step in (24,27,74,167,196) for a in ('input','reference',*'ABCD')
            if (step,a)!=(196,'B')}
    check(set(extracted)==wanted,'unexpected set of complete subjects')
    return extracted


def specifications(source):
    topic=source['earlier']
    if topic==24:
        for i in range(2):
            yield dict(link=digest(source),test='stage',part=0,reverse=False,attempt=i,keys=[])
        return
    codes=coordinates(topic)
    for position in range(0,len(codes),BATCH):
        some=codes[position:position+BATCH]
        for reverse in (False,True):
            yield dict(link=digest(source),test='grid',part=position//BATCH,reverse=reverse,
                       attempt=0,keys=some[::-1] if reverse else some)


def stage(value):
    phase,kind=value
    return (phase in PHASES and kind in TYPES or
            phase in ('positive','negative','complaint') and kind=='unexpected' or
            value==['finished','ok'] or value==['unavailable','unknown'])


def inspect_record(template,record):
    check(set(record)=={'job','script','payload','digest','report','result','duration_ms','start_ms'}
          and record['job']==digest(template) and record['script']==template['script']
          and all(HEX.fullmatch(record[k]) for k in ('report','script','payload'))
          and record['digest']==digest({k:v for k,v in record.items() if k!='digest'})
          and type(record['duration_ms'])is int and record['duration_ms']>=0
          and type(record['start_ms'])is int and record['start_ms']>0,'unbound record')
    result=record['result']
    if template['test']=='stage':
        check(isinstance(result,list) and len(result)==2 and stage(result),'unexpected stage')
        return [result]
    return classify(result,len(template['keys']))


def merge(values):
    check(len(values)==2,'missing direction')
    if 'unavailable' in values:return 'unavailable'
    return values[0] if values[0]==values[1] else 'unstable'


def contrasts(topic,vector):
    check(set(vector)==set(coordinates(topic)),'incomplete boundary grid')
    factors=[]
    for j,key in enumerate(DIM[topic]):
        for lo,hi in combinations(sorted({p[j] for p in vector}),2):
            count=Counter()
            for code,a in vector.items():
                if code[j]!=lo:continue
                b=vector[code[:j]+hi+code[j+1:]]
                if a in UNRESOLVED or b in UNRESOLVED:count['unknown']+=1
                elif a=='ok' and b!='ok':count['lost']+=1
                elif a!='ok' and b=='ok':count['gained']+=1
                elif a==b=='ok':count['both_pass']+=1
                else:count['both_fail']+=1
            factors.append(dict(factor=key,levels=lo+hi,total=sum(count.values()),
                                **{k:count[k] for k in ('unknown','lost','gained','both_fail','both_pass')}))
    return factors


def rollup(topic,answers):
    if topic==24:
        check(len(answers)==2,'stage repeats')
        return dict(observed=answers[0] if answers[0]==answers[1] else ['unstable','unknown'])
    observed={code:merge(pair) for code,pair in answers.items()}
    landmarks={label:observed[key] for label,key in LANDMARKS[topic].items()}
    return dict(counts=dict(Counter(observed.values())),landmarks=landmarks,
                effects=contrasts(topic,observed),coordinates=observed)


def report(root):
    gate=load(root/'journal/boundary-inputs.json')
    check(gate['frozen_files'][REG]==filehash(root/REG),'changed matrix')
    jobs=selected(root)
    order=iter(zip(rows(root/REG),rows(root/RAW),strict=True))
    result=[]
    calls=cost=attempts=0
    scripts={}
    for (step,arm),source in jobs.items():
        topic=source['earlier']
        block=defaultdict(list)
        phases=[]
        for expected in specifications(source):
            plan,raw=next(order)
            check(set(plan)==set(expected)|{'script','expressions'} and expected.items()<=plan.items()
                  and len(plan['expressions'])==(1 if topic==24 else BATCH)
                  and all(HEX.fullmatch(h)for h in plan['expressions']),'unregistered grid')
            k=(step,expected['part'],expected['reverse'])
            identity=(plan['expressions'],plan['script'])
            check(scripts.setdefault(k,identity)==identity,'different inputs between arms')
            values=inspect_record(plan,raw)
            if topic==24:phases.extend(values)
            else:
                for code,v in zip(expected['keys'],values,strict=True):block[code].append(v)
            cost+=raw['duration_ms']
            calls+=1
            attempts+=1 if topic==24 else 3
        if topic!=24:
            hashes=[]
            for part in range(len(coordinates(topic))//BATCH):
                direct=scripts[step,part,False][0]
                check(direct==scripts[step,part,True][0][::-1],'incorrect reversal')
                hashes+=direct
            check(len(set(hashes))==len(coordinates(topic)),'non-unique expressions')
        result.append(dict(step=step,earlier=topic,arm=arm,id=source['subject'].get('id'),
                           **rollup(topic,phases if topic==24 else block)))
    check(next(order,None)is None,'unexpected trial')
    check(all(scripts[167,i,r][0]==scripts[196,i,r][0] for i in range(6) for r in (False,True)),
          'prior check changed between versions')
    return dict(containers=calls,executions=attempts,duration_ms=cost,results=result)
