"""Регистрация остановки. Не раскрывает текст/оценки, не меняет ни БД, ни маркеры."""
from pathlib import Path
import sys
import hashlib
import datetime as dt
import json
import shutil

ROOT = Path.cwd().resolve()
BAD = '144a5f3a39a018350f9b2b900a739c55eca32140f024d8e264bb53e0c03dbb6a'
TARGET = 'hist05'
ORIGIN = ROOT / 'raw' / TARGET
COPY = ROOT / 'work/recovery/hist05-wave233'
OUT = ROOT / 'evidence/stop233.json'
FILES = ('response.json','trace.jsonl','patch.diff','physical.manifest','verdict.json','changes.json')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def check(ok, label):
    if not ok:
        raise ValueError(label)


if __name__ == '__main__':
    check(sys.flags.isolated and ROOT == Path(__file__).resolve().parents[1], 'lab only')
    check(not COPY.exists() and not OUT.exists(), 'new stop only')
    files = read(ROOT / 'journal/freeze-hist05.json')['files']
    for path, h in files.items():
        check(sha(ROOT / 'reg/hist05' / path) == h, 'modified plan')
    check(not list(ORIGIN.glob('ledger.sqlite-*')), 'live WAL')
    check(not (ROOT / 'journal/hist05-233.json').exists(), 'already anchored')
    sys.path.insert(0,str(ROOT / 'reg/hist05/engine'))
    from common import rows
    import cost
    from ledger import Ledger
    plan = rows(ROOT / 'reg/hist05/plan.jsonl')
    block = [p['id'] for p in plan if p['wave']==233]
    check(len(block) == 6 and block[3] == BAD, 'different row')
    check(all((p['step'],p['slot']) == (200,1) for p in plan if p['wave']==233), 'position')
    anchor = ROOT / 'journal/hist05-232.json'
    artifacts = {}
    COPY.mkdir()
    for path in [ORIGIN / 'ledger.sqlite', ORIGIN / 'sealed.jsonl', anchor]:
        h = sha(path)
        shutil.copyfile(path, COPY/path.name)
        check(sha(COPY/path.name) == h, 'copy mismatch')
        artifacts[path.relative_to(ROOT).as_posix()] = h
    for rid in block:
        for name in FILES:
            path = ORIGIN / 'packets' / rid[:20] / name
            artifacts[path.relative_to(ROOT).as_posix()] = sha(path)
    check(len(artifacts) == 39, 'manifest')
    with Ledger(COPY / 'ledger.sqlite', plan, anchor=read(anchor), resume=True) as db:
        tip = db.anchor()
        check(tip == dict(events=5227,head='dc99c030afb27e34b6efebc4d4fd6a28812d801e7ca2c3b8687980803311fcad'), 'different tip')
        for p in plan:
            if p['wave'] != 233:
                check(db.state(p['id']) == ('sealed' if p['wave']<233 else 'planned'), 'earlier or later row')
        check([db.state(k) for k in block] == ['sealed']*3+['judged']+['response_saved']*2, 'row drift')
    trace = cost.read_trace(ORIGIN / 'packets' / BAD[:20] / 'trace.jsonl')
    check(trace[38]['event']==trace[39]['event']=='usage' and trace[38]['body']==trace[39]['body']
          and trace[39]['ms']-trace[38]['ms']==702, 'not identical')
    final = trace[-1]['body']
    check(not final.get('usage') and final['usage_lower_bound']==trace[39]['body']['total'], 'expected lower bound')
    check(all(sha(ROOT/k)==h for k,h in artifacts.items()), 'source changed')
    check(sha(COPY/'ledger.sqlite') == artifacts['raw/hist05/ledger.sqlite'], 'db changed')
    capture = dict(run=TARGET,wave=233,step=200,slot=1,anchor=read(anchor)['head'],
                   states=dict(sealed=1035,judged=1,response_saved=2,planned=42),**tip,
                   utc=dt.datetime.now(dt.timezone.utc).isoformat(),id=BAD,events_duplicated=[38,39],
                   bill=trace[38]['body'],receipt_kind='usage_lower_bound',artifacts=artifacts)
    with OUT.open('x',encoding='utf-8',newline='\n') as f:
        json.dump(capture,f,ensure_ascii=False,indent=2)
        f.write('\n')
    print(sha(OUT),len(artifacts),tip['events'],'lower bound',capture['bill']['total']['totalTokens'])
