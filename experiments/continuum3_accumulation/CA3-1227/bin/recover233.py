"""Восстановление только числовой нижней границы одного ID. Опись неизменна."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import types

ROOT=Path(__file__).resolve().parents[1]
STOP='858de77b9476801a949009f79072d381654cb2a19cd19e3a40c526a9bb4df658'
RID='144a5f3a39a018350f9b2b900a739c55eca32140f024d8e264bb53e0c03dbb6a'
R=ROOT/'raw/hist05'
E=ROOT/'reg/hist05'


def check(ok, label):
    if not ok:
        raise ValueError(label)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def run(write, proof):
    check(ROOT==Path.cwd().resolve() and sys.flags.isolated and sys.flags.dont_write_bytecode, 'isolated local lab only')
    pre=ROOT/'evidence/stop233.json'
    check(sha(pre)==STOP and not (ROOT/'journal/hist05-233.json').exists(), 'not the original stop')
    check(not list(R.glob('ledger.sqlite-*')), 'live WAL')
    before=read(pre)
    for k,h in read(ROOT/'journal/freeze-hist05.json')['files'].items():
        check(sha(E/k)==h,k)
    for k,h in before['artifacts'].items():
        check(sha(ROOT/k)==h,k)
    saved=ROOT/'work/recovery/hist05-wave233/ledger.sqlite'
    check(sha(saved)==sha(R/'ledger.sqlite'), 'different copy')
    sys.path.insert(0,str(E/'engine'))
    from common import rows, digest
    from ledger import Ledger
    import cost
    plan=rows(E/'plan.jsonl')
    block=[p['id'] for p in plan if p['wave']==233]
    check(len(block)==6 and before['id']==block[3]==RID and before['run']=='hist05','target')
    folder=R/'packets'/RID[:20]
    trace=cost.read_trace(folder/'trace.jsonl')
    bills=[(i,x['body']) for i,x in enumerate(trace) if x['event']=='usage']
    expected=trace[-1]['body'].get('usage_lower_bound')
    check(trace[-1]['event']=='complete' and expected and not trace[-1]['body'].get('usage'),'not a lower bound')
    check(len(bills)==13 and bills[-2:]==[(38,before['bill']),(39,before['bill'])]
          and trace[39]['ms']-trace[38]['ms']==702 and expected==before['bill']['total'],'not the same duplicate')
    try:
        cost.verify_usage([x for _,x in bills],expected)
    except ValueError as exc:
        check(str(exc)=='usage cumulative mismatch','unexpected cause')
    else:
        raise ValueError('original failure absent')

    def at_233(raw,final):
        check(raw==[b for _,b in bills] and final==expected,'unexpected projection')
        unique=[b for i,b in bills if i!=39]
        total=cost.verify_usage(unique,final)
        check(total==final==unique[-1]['total'],'different lower bound')
        return total

    meter=types.FunctionType(cost.meter.__code__,dict(vars(cost),verify_usage=at_233))
    target=R/'ledger.sqlite' if write else saved
    with Ledger(target,plan,anchor=read(ROOT/'journal/hist05-232.json'),resume=True) as db:
        check(db.anchor()=={k:before[k] for k in ('events','head')},'changed journal')
        check([db.state(i) for i in block]==['sealed']*3+['judged']+['response_saved']*2,'different states')
        record=db.record(RID)
        measure=meter(record,folder)
        check(measure['engine_receipts']==13 and measure['incomplete_usage_lower_bound']==expected
              and all(measure[k] is None for k in ('input_tokens','output_tokens','cached_input','cache_write',
                                                    'reasoning_subset','shadow_deci_microusd')), 'not censored')
        for rid in block:
            if rid!=RID:
                cost.meter(db.record(rid), R/'packets'/rid[:20])
        usage=[dict(seq=i,ms=trace[i]['ms'],**v) for i,v in bills]
        record_summary=dict(id=RID,run='hist05',usage=usage,artifacts={'trace.jsonl':sha(folder/'trace.jsonl')},
                            completion={'usage':None,'usage_lower_bound':expected},metering=measure)
        proof_path=ROOT/'evidence/counter233.json'
        print('raw 13; duplicate [38,39]; 12 increments; lower bound',expected['totalTokens'],
              'measurement',digest(measure),'sequence',digest(usage),'trace',sha(folder/'trace.jsonl'))
        if proof:
            with proof_path.open('x',encoding='utf-8',newline='\n') as f:
                json.dump(record_summary,f,ensure_ascii=False,indent=2)
                f.write('\n')
        check(read(proof_path)==record_summary,'different calculated values')
        if write:
            gate=read(ROOT/'journal/recovery233-plan.json')
            for k,v in gate['frozen_files'].items():
                check(sha(ROOT/k)==v, 'different recovery procedure')
            db.seal(RID,measure)
            check(db.state(RID)=='sealed' and db.record(RID)['response']==record['response'],'response changed')
            print('recorded one meter; no issue, no answer, no judgment added',db.anchor())


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    mode=a.add_mutually_exclusive_group()
    mode.add_argument('--seal-once',action='store_true')
    mode.add_argument('--record-proof',action='store_true')
    opt=a.parse_args()
    run(opt.seal_once,opt.record_proof)
