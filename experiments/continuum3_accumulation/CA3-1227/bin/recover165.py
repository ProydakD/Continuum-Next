"""Офлайн-закрытие ровно одной регистрации. Не создаёт выдач, не читает оценок."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import types

ROOT=Path(__file__).resolve().parents[1]
RUN='hist02'
BAD='0ef6bf6dd2f7fabb96d8bc5e057e9224ae506aa525c31dfc96ab890c4d8a060b'
CASE='d3e752969f620d891edba2b10831a997d5d7ec1aa2b006707b94997bca16fb76'


def check(v,m):
    if not v:raise ValueError(m)


def read(p):return json.loads(p.read_bytes())
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def run(commit):
    check(ROOT==Path.cwd() and sys.flags.isolated and sys.flags.dont_write_bytecode,'isolated local lab only')
    pre=ROOT/'evidence/stop165.json'
    check(sha(pre)==CASE,'not the registered stop')
    prior=read(pre)
    root=ROOT/'raw'/RUN
    source=ROOT/'reg'/RUN
    engine=source/'engine'
    for k,h in read(ROOT/'journal/freeze-hist02.json')['files'].items():check(sha(source/k)==h,k)
    for k,h in prior['artifacts'].items():check(sha(ROOT/k)==h,k)
    check(not (ROOT/'journal/hist02-165.json').exists(),'closed')
    sys.path.insert(0,str(engine))
    from common import rows,load,digest
    from ledger import Ledger
    import cost
    plan=rows(source/'plan.jsonl')
    block=[x['id'] for x in plan if x['wave']==165]
    check(prior['id']==block[0]==BAD,'wrong case')
    folder=root/'packets'/BAD[:20]
    trace=cost.read_trace(folder/'trace.jsonl')
    bills=[(i,x['body']) for i,x in enumerate(trace) if x['event']=='usage']
    expected=trace[-1]['body']['usage']
    check(len(bills)==32 and expected and prior['events_duplicated']==[50,51],'unexpected stop')
    check(trace[50]['event']==trace[51]['event']=='usage' and
          trace[50]['body']==trace[51]['body']==prior['bill'] and trace[50]['ms']<trace[51]['ms'],'not exact duplicate')
    try:cost.verify_usage([v for _,v in bills],expected)
    except ValueError as ex:check(str(ex)=='usage cumulative mismatch','unexpected cause')
    else:raise ValueError('reproduction absent')
    def at_165(raw,final):
        check(raw==[b for _,b in bills] and final==expected,'unexpected bills')
        trimmed=[b for i,b in bills if i!=51]
        total=cost.verify_usage(trimmed,final)
        check(total==expected==trimmed[-1]['total'],'different terminal counts')
        return total
    # Журнал и все 32 уведомление неизменны. Только локальный расчёт одной суммы по 31 приращениям.
    local_meter=types.FunctionType(cost.meter.__code__,dict(vars(cost),verify_usage=at_165))
    target=root/'ledger.sqlite' if commit else ROOT/'work/recovery/hist02-wave165/ledger.sqlite'
    if not commit:check(sha(target)==sha(root/'ledger.sqlite'),'copy differs')
    with Ledger(target,plan,anchor=load(ROOT/'journal/hist02-164.json'),resume=True) as db:
        check(db.anchor()=={k:prior[k] for k in ('events','head')},'changed journal')
        check([db.state(i) for i in block]==['judged','response_saved','response_saved','response_saved'],'state drift')
        before=db.record(BAD)
        measure=local_meter(before,folder)
        check(measure['engine_receipts']==32 and measure['input_tokens']==expected['inputTokens'] and
              measure['cached_input']==expected['cachedInputTokens'] and measure['output_tokens']==expected['outputTokens'],
              'failed accounting')
        # Проверить, что остальные строки не нуждаются в специальном правиле.
        for rid in block[1:]:
            cost.meter(db.record(rid),root/'packets'/rid[:20])
        print('raw 32; duplicate [50,51]; 31 verified increments; terminal total',expected['totalTokens'],
              'measurement',digest(measure))
        if commit:
            gate=read(ROOT/'journal/recovery165-plan.json')
            for k,v in gate['frozen_files'].items():check(sha(ROOT/k)==v,'recovery procedure drift')
            db.seal(BAD,measure)
            check(db.state(BAD)=='sealed' and db.record(BAD)['response']==before['response'],'primary changed')
            print('recorded one meter; no issue, no answer, no judgment added',db.anchor())


if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('--seal-once',action='store_true')
    run(a.parse_args().seal_once)
