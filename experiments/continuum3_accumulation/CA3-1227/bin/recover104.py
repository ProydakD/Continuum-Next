"""Офлайн-закрытие ровно одной регистрации. Не создаёт выдач, не читает оценок."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import types

ROOT=Path(__file__).resolve().parents[1]
RUN='hist02'
BAD='355dcd437654d5401c57289a0597564e48d6aa85774115f6e4cbbbbc32909d68'
CASE='09d04f1ef9f2d8c38750dff31e1e236c6baf125a68ad467f5843dcd8906350c0'


def check(v,m):
    if not v:raise ValueError(m)


def read(p):return json.loads(p.read_bytes())
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def run(commit):
    check(ROOT==Path.cwd() and sys.flags.isolated and sys.flags.dont_write_bytecode,'isolated local lab only')
    pre=ROOT/'evidence/stop104.json'
    check(sha(pre)==CASE,'not the registered stop')
    prior=read(pre)
    root=ROOT/'raw'/RUN
    source=ROOT/'reg'/RUN
    engine=source/'engine'
    for k,h in read(ROOT/'journal/freeze-hist02.json')['files'].items():check(sha(source/k)==h,k)
    for k,h in prior['artifacts'].items():check(sha(ROOT/k)==h,k)
    check(not (ROOT/'journal/hist02-104.json').exists(),'closed')
    sys.path.insert(0,str(engine))
    from common import rows,load,digest
    from ledger import Ledger
    import cost
    plan=rows(source/'plan.jsonl')
    block=[x['id'] for x in plan if x['wave']==104]
    check(prior['id']==block[2]==BAD,'wrong case')
    folder=root/'packets'/BAD[:20]
    trace=cost.read_trace(folder/'trace.jsonl')
    bills=[(i,x['body']) for i,x in enumerate(trace) if x['event']=='usage']
    expected=trace[-1]['body']['usage']
    check(len(bills)==31 and expected and prior['events_duplicated']==[83,84],'unexpected stop')
    check(trace[83]['event']==trace[84]['event']=='usage' and
          trace[83]['body']==trace[84]['body']==prior['bill'] and trace[83]['ms']<trace[84]['ms'],'not exact duplicate')
    try:cost.verify_usage([v for _,v in bills],expected)
    except ValueError as ex:check(str(ex)=='usage cumulative mismatch','unexpected cause')
    else:raise ValueError('reproduction absent')
    def at_104(raw,final):
        check(raw==[b for _,b in bills] and final==expected,'unexpected bills')
        trimmed=[b for i,b in bills if i!=84]
        total=cost.verify_usage(trimmed,final)
        check(total==expected==trimmed[-1]['total'],'different terminal counts')
        return total
    # Журнал и все 31 уведомление неизменны. Только локальный расчёт одной суммы по 30 приращениям.
    local_meter=types.FunctionType(cost.meter.__code__,dict(vars(cost),verify_usage=at_104))
    target=root/'ledger.sqlite' if commit else ROOT/'work/recovery/hist02-wave104/ledger.sqlite'
    if not commit:check(sha(target)==sha(root/'ledger.sqlite'),'copy differs')
    with Ledger(target,plan,anchor=load(ROOT/'journal/hist02-103.json'),resume=True) as db:
        check(db.anchor()=={k:prior[k] for k in ('events','head')},'changed journal')
        check([db.state(i) for i in block]==['sealed','sealed','judged','response_saved'],'state drift')
        before=db.record(BAD)
        measure=local_meter(before,folder)
        check(measure['engine_receipts']==31 and measure['input_tokens']==expected['inputTokens'] and
              measure['cached_input']==expected['cachedInputTokens'] and measure['output_tokens']==expected['outputTokens'],
              'failed accounting')
        # Проверить, что четвёртая строка не нуждается в специальном правиле.
        final=db.record(block[3])
        cost.meter(final,root/'packets'/block[3][:20])
        print('raw 31; duplicate [83,84]; 30 verified increments; terminal total',expected['totalTokens'],
              'measurement',digest(measure))
        if commit:
            gate=read(ROOT/'journal/recovery104-plan.json')
            for k,v in gate['frozen_files'].items():check(sha(ROOT/k)==v,'recovery procedure drift')
            db.seal(BAD,measure)
            check(db.state(BAD)=='sealed' and db.record(BAD)['response']==before['response'],'primary changed')
            print('recorded one meter; no issue, no answer, no judgment added',db.anchor())


if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('--seal-once',action='store_true')
    run(a.parse_args().seal_once)
