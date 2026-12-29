"""Проверка загрузки и простейшего разбора, только в исходной лаборатории, только в Docker."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import sys
import time

ROOT=Path.cwd().resolve()
if __name__=='__main__':sys.path[:0]=[str(ROOT/'analysis'),str(ROOT/'lab')]
from facts import check,data,digest,emit,filehash,load,rows,sha,uniq
from check_previous import kit
from public_applications import edits
from dialect_scope import design,normalize,report,REG,PLAN,OUT,EXPECTED

# Данный модуль не импортирует проверяемые пакеты. Текст только для штатной капсулы проекта.
CHECKS="""import json,sys,warnings
from pathlib import Path
warnings.filterwarnings('ignore')
sys.path[:0]=[str(Path('src').resolve()),'/tmp/deps']
from sqlfluff.core import Linter
from sqlfluff.core.dialects import _dialect_lookup
text='SELECT Name FROM Account'
def observe(k):
    if k not in _dialect_lookup:return 'missing'
    try:
        worker=Linter(dialect=k)
    except ValueError as exc:
        repeated='is already registered in' in str(exc)
        if repeated and 'DropTypeStatementSegment' in str(exc):return 'init_drop'
        return 'init_repeat' if repeated else 'init'
    except Exception:
        return 'init'
    try:
        result=worker.parse_string(text)
        tree=result.tree if hasattr(result,'tree')else result[0]
        errors=result.violations if hasattr(result,'violations')else result[1]
        ok=(not errors and tree is not None and tree.raw==text and not list(tree.recursive_crawl('unparsable')))
        return 'ok' if ok else 'not_clean'
    except Exception:
        return 'parse'
observations=[observe(k) for k in dialects]
print('OBSERVED:'+json.dumps([sorted(dialects)==sorted(_dialect_lookup),observations]))
"""


def roster(content):
    spec=re.search(r'(?ms)^_dialect_lookup\s*=\s*\{(.*?)^\}',content.decode('utf8'))
    check(spec is not None,'untested registry')
    names=re.findall(r'(?m)^    ["\x27]([a-z0-9_]+)["\x27]\s*:',spec.group(1))
    check(len(names)==len(set(names)) and 2<=len(names)<=50,'invalid dialect roster')
    return sorted(names)


def programs(names,backwards):
    return ('dialects='+repr(names[::-1]if backwards else names)+'\n'+CHECKS).encode()


def inventory(bridge,cards):
    found=[]
    for step,card in sorted(cards.items()):
        _,state=bridge._card(card['key'])
        check(digest(state['files'])==card['visible'],'changed state')
        sig=state['files'][EXPECTED]
        blob=bridge.read(sig)
        check(sha(blob)==sig,'bad source digest')
        found.append(dict(step=step,registry=sig,visible=card['visible'],dialects=roster(blob)))
    return found


def tasks(bridge,cards,spec):
    scope={t:(q,)for t,q in cards.items()}
    for target in design(ROOT,spec):
        step=target['step']
        _,state=bridge._card(target['key'])
        params=edits(bridge,scope,target,state)
        names=spec[step-1]['dialects']
        for rev in (False,True):
            script=programs(names,rev)
            job=dict(source=target,reverse=rev,script=sha(script))
            yield job,state,params,script,names


def parse_output(response):
    out=dict(matches=None,results=None,status='unavailable')
    check(len(response)==1,'isolation')
    r=response[0]
    if r['status']=='timeout':
        out['status']='timeout'
    elif r['status']=='test' and not r['exit']:
        matches=[s[len('OBSERVED:'):]for s in r['output'].splitlines()if s.startswith('OBSERVED:')]
        if len(matches)==1:
            same,values=json.loads(matches[0])
            return dict(matches=same,results=values,status='measured')
    elif r['status']=='test':out['status']='process'
    return out


def evaluate(bridge,cache,parts):
    from common import durable
    job,state,changes,script,dialects=parts
    key=digest(job)
    f=cache/(key+'.json')
    if not f.exists():
        start=time.time_ns()//1000000
        clock=time.monotonic_ns()
        packet=bridge._pack(state,changes,{'case/extra.py':script})
        raw=bridge._run(packet)
        elapsed=(time.monotonic_ns()-clock)//1000000
        row=dict(job=key,script=job['script'],payload=sha(packet),response=digest(raw),
                 start_ms=start,duration_ms=elapsed,**parse_output(raw))
        row['digest']=digest(row)
        normalize(row,job,dialects)
        durable(f,data(row)+b'\n')
    record=load(f)
    normalize(record,job,dialects)
    return record


def check_gate(stage):
    for p,sig in load(ROOT/'journal'/('dialect-'+stage+'.json'))['frozen_files'].items():
        check(filehash(ROOT/p)==sig,'updated source '+p)


def main(args):
    from common import durable
    check_gate('design')
    bridge,_=kit()
    cards={c['step']:c for c in rows(ROOT/'export/hist02/cards.jsonl')if not c['slot']}
    spec=inventory(bridge,cards)
    plans=tasks(bridge,cards,spec)
    if args.action=='smoke':
        cache=ROOT/'work/dialect-smoke'
        cache.mkdir()
        completed=[]
        for parts in plans:
            job=parts[0]
            target=job['source']
            if target['step'] not in (1,27,200) or target['arm']!='input':continue
            r=evaluate(bridge,cache,parts)
            check(r['status']=='measured' and r['matches'],'technical preflight failed')
            print(target['step'],job['reverse'],r['duration_ms'],len(r['results']),flush=True)
            completed.append(dict(plan=job,observation=r))
        check(len(completed)==6,'smoke selection')
        durable(ROOT/'evidence/dialect-smoke.jsonl',emit(completed))
        return
    if args.action=='register':
        check_gate('smoke')
        jobs=list(x[0]for x in plans)
        check(len({digest(j) for j in jobs})==len(jobs)==2382,'coverage')
        check(not any((ROOT/p).exists()for p in (REG,PLAN,OUT)),'new destinations only')
        durable(ROOT/REG,emit(spec))
        durable(ROOT/PLAN,emit(jobs))
        print(len(spec),len(jobs),filehash(ROOT/PLAN),flush=True)
        return
    check_gate('inputs')
    check(emit(spec)==(ROOT/REG).read_bytes(),'changed inputs')
    def verified():
        for parts,registered in zip(plans,rows(ROOT/PLAN),strict=True):
            check(parts[0]==registered,'wrong binding')
            yield parts
    if args.action=='verify':
        print('local inputs',sum(1 for _ in verified()),'measured',report(ROOT)[0]['status'])
        return
    cache=ROOT/'work/dialect-both'
    cache.mkdir(exist_ok=True)
    check(cache.resolve()==cache and not (ROOT/OUT).exists(),'invalid output')
    items=[]
    current=verified()
    with ThreadPoolExecutor(max_workers=args.threads)as pool:
        while True:
            batch=[]
            for _ in range(24):
                t=next(current,None)
                if t is None:break
                batch.append(t)
            if not batch:break
            items.extend(pool.map(lambda p:evaluate(bridge,cache,p),batch))
            if len(items)%96==0:print('checked',len(items),'of 2382',flush=True)
    check(len(items)==2382,'missing trials')
    durable(ROOT/OUT,emit(items))
    stats,_=report(ROOT)
    print('done',stats['status'],stats['duration_ms'],filehash(ROOT/OUT))


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('action',choices=['smoke','register','execute-local','verify'])
    a.add_argument('--threads',type=int,choices=[1,2],default=1)
    main(a.parse_args())
