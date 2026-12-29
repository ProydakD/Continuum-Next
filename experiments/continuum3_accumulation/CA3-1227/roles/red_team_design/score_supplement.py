"""s1 — Docker-валидатор, без импорта движка и без загрузки результатов серий."""
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from replay import IMAGE, ORACLE, WITNESSES, canonical, files, probe, sha
from supplement import TESTS, script


def task(case):
    assert case in TESTS
    folder = ORACLE/'cases'/case
    meta = json.loads((folder/'meta.json').read_bytes())
    visible = files(folder/'visible')
    assert {k:sha(v.encode()) for k,v in visible.items()} == meta['visible']
    assert meta['task']==sha((folder/'task.txt').read_bytes())
    assert meta['judge']==sha((folder/'hidden.py').read_bytes())
    assert meta['environment']['image']==IMAGE
    assert sha(canonical({'files':meta['visible'],'environment':meta['environment']}))==meta['snapshot']
    return folder,meta,visible


def job(case,label,materials):
    return {'label':label,'entry':'extra.py','stdin':'',
            'files':{**materials,'extra.py':script(case)}}


def inventory():
    inputs={}
    for case in sorted(TESTS):
        folder,meta,_=task(case)
        inputs[case]={k:meta[k] for k in ('task','snapshot','judge')}
        inputs[case]['s1_extra_sha256']=sha(script(case).encode())
        inputs[case]['meta_sha256']=sha((folder/'meta.json').read_bytes())
    return inputs


def calibration():
    summary={}
    for case in sorted(TESTS):
        folder,meta,visible=task(case)
        variants={'visible':visible}
        for label in ('reference','alternative','wrong'):
            src=files(folder/label)
            assert sha(src['streams.py'].encode())==meta['implementation_sha256'][label]
            assert visible | {'streams.py':src['streams.py']} == src
            variants[label]=src
        if case in WITNESSES:
            before,after,_=WITNESSES[case]
            code=variants['reference']['streams.py']
            assert code.count(before)==1
            variants['mutation']=visible | {'streams.py':code.replace(before,after)}
        result=probe([job(case,label,src) for label,src in variants.items()])
        for name,value in result['outcomes'].items():
            if (value['extra.py']=='pass') != (name in ('reference','alternative')):
                raise ValueError(f'{case} {name} {value}')
        summary[case]=result
    return summary


def score():
    freeze=json.loads((HERE/'s1.freeze.json').read_bytes())
    assert freeze['inputs']==inventory() and freeze['image']==IMAGE
    assert all(sha((HERE/p).read_bytes())==h for p,h in freeze['layer'].items())
    payload=json.load(sys.stdin)
    assert set(payload)=={'case','sha256','streams.py'}
    code=payload['streams.py']
    case=payload['case']
    assert isinstance(code,str) and len(code.encode())<=65536
    assert sha(code.encode())==payload['sha256']
    _,_,visible=task(case)
    # Отдельный контейнер ровно на одну обезличенную сдачу; никакого кода на хосте.
    result=probe([job(case,'blind',visible | {'streams.py':code})])
    return {'case':case,'sha256':payload['sha256'],'s1':result['outcomes']['blind']['extra.py'],
            'batch_sha256':result['batch_sha256'],'script_sha256':sha(script(case).encode())}


if __name__=='__main__':
    if not __debug__ or not sys.flags.isolated:
        raise SystemExit('Use Python -IB without -O')
    if sys.argv[1:]==['--controls']:
        summary=calibration()
    elif sys.argv[1:]==['--inventory']:
        summary=inventory()
    elif sys.argv[1:]==['--blind']:
        summary=score()
    else:
        raise SystemExit('Expected --controls, --inventory or --blind')
    print(json.dumps(summary,ensure_ascii=False,indent=2,sort_keys=True))
