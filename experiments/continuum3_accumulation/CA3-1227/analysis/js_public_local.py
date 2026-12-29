"""Только лаборатория: отдельное статическое наблюдение ESLint, без исполнения примеров."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import time
ROOT = Path(__file__).resolve().parents[1]
if __name__ == '__main__':
    sys.path[:0]=[str(ROOT/'analysis'),str(ROOT/'lab')]
from facts import check, digest, emit, filehash, load, sha
import esl_samples as samples
import js_public as public


def patched(text, messages):
    cuts = []
    for msg in messages:
        fix = msg.get('fix')
        if fix is None:
            continue
        if not isinstance(fix,dict) or not isinstance(fix.get('text'),str):
            return False,None
        span = fix.get('range')
        if not isinstance(span,list) or len(span)!=2 or not all(type(i) is int for i in span):
            return False,None
        a,b = span
        if not 0<=a<=b<=len(text):
            return False,None
        cuts.append((a,b,fix['text']))
    if not cuts:
        return True,None
    edge = len(text)+1
    for a,b,word in sorted(cuts,reverse=True):
        if b>edge or a==edge:
            return False,None
        text = text[:a]+word+text[b:]
        edge = a
    return True,sha(text.encode())


def observe(rule,case,diags):
    trace = digest(diags)
    if any(d.get('fatal') or not d.get('ruleId') for d in diags):
        return dict(status='parse_config',trace=trace)
    if any(d['ruleId']!=rule for d in diags):
        return dict(status='other_rule',trace=trace)
    count = len(diags)
    fixed = end = None
    if case['endColumn'] is not None and count==1:
        end = diags[0].get('endColumn')
    if case['output'] is not None:
        ok,fixed = patched(case['code'],diags)
        if not ok:
            return dict(status='invalid_fix',trace=trace)
    return dict(status='observed',count=count,endColumn=end,fixed=fixed,trace=trace)


def inputs(batch):
    import witness
    bridge,helper = witness.resolved('p05')
    jobs = []
    for q in batch:
        if not q['cases']:
            continue
        item = q['item']
        samples.check_visible(bridge,item)
        cases = [dict(rule=item['rule'],code=c['code'],opts=c['opts'],settings=c['settings'])
                 for c in q['cases']]
        for s in item['states']:
            changes = samples.local_changes(ROOT,bridge,helper,item,s)
            for n in (1,2,3):
                jobs.append((q,s,n,changes,cases))
    return bridge,jobs


def run(bridge,q,state,n,changes,cases):
    from common import durable
    pos = public.coords(q,state,n)
    path = ROOT/'work/js-public'/(digest(pos)+'.json')
    if path.exists():
        r=load(path)
        public.validate(r,q,state,n)
        return r
    start,clock = time.time_ns()//1000000,time.perf_counter_ns()
    try:
        replies = bridge.verify_cases(q['item']['key'],changes,cases)
        obs = [observe(q['item']['rule'],c,r) for c,r in zip(q['cases'],replies,strict=True)]
    except (bridge.CandidateError,bridge.InfrastructureError) as err:
        code = 'tool' if isinstance(err,bridge.CandidateError) else 'container'
        obs = [dict(status=code,trace=digest([pos['source'],pos['edit'],code])) for c in cases]
    r = dict(pos,observations=obs,start_ms=start,ms=(time.perf_counter_ns()-clock)//1000000)
    public.validate(r,q,state,n)
    durable(path,emit([r]))
    return r


def main():
    from common import durable
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode',choices=('check-inputs','execute-local'))
    cli.add_argument('--threads',type=int,choices=(1,2,3),default=1)
    args = cli.parse_args()
    check(Path.cwd()==ROOT,'Запускать только в исходной лаборатории')
    batch = public.read_plan(ROOT)
    bridge,jobs = inputs(batch)
    check(len(jobs)==342,'ESLint: состав применения')
    if args.mode=='check-inputs':
        print(len(jobs),'checked')
        return
    dest = ROOT/'export'/samples.RUN/public.TRIALS
    check((ROOT/'journal/js-public-inputs.json').is_file() and not dest.exists(),
          'ESLint: опись не опечатана или уже исполнена')
    with ThreadPoolExecutor(max_workers=args.threads) as pool:
        results = []
        for n,r in enumerate(pool.map(lambda j:run(bridge,*j),jobs),1):
            results.append(r)
            if n%60==0 or n==len(jobs):
                print(n,'of',len(jobs),flush=True)
    public.assess(batch,results)
    durable(dest,emit(results))
    print(filehash(dest))


if __name__=='__main__':
    main()
