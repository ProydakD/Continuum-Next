"""Проверить состав двух отсечек без выдачи, оценки ответов или раскрытия исходов."""
import argparse
from collections import Counter
import json
from pathlib import Path
from facts import check,filehash,load,rows,sha

INITIAL='initial-stop-hist02'
SECOND='terminal-stop-hist02'


def membership(plan,stream,stamp,point):
    block=[p for p in plan if p['wave']<=stamp['wave']]
    original=stream.splitlines(keepends=True)
    check(len(block)==stamp['sealed'] and len(block)<=len(original),'omitted ID')
    check(sha(b''.join(original[:len(block)]))==stamp['files']['sealed.jsonl'],'changed prefix')
    keys=['id','snapshot','task','judge']
    for line,p in zip(original,block):
        entry=json.loads(line)
        check(all(entry[k]==p[k] for k in keys),'prefix not exactly original assignments')
    main={a:[p['step'] for p in block if p['arm']==a and p['role']=='main'] for a in 'ABCD'}
    n=max(main['A'])
    check(all(values==list(range(1,n+1)) for values in main.values()),'unequal main sequences')
    rebuilds=[p['step'] for p in block if p['role']=='rebuild' and p['arm']=='D10']
    check(rebuilds==[i for h in (25,50,100,200) for i in range(h-9,h+1) if i<=n],
          'not the original D10 steps')
    observed=Counter((p['step'],p['slot'],p['arm']) for p in block if p['role']=='probe')
    horizons=(10,25,50,100,200)
    expected=Counter((h,s,a) for j,h in enumerate(horizons) for s in range(1,9)
                     if h+8*j+s<=stamp['wave'] for a in ('A','B','C','D','D0','D10'))
    check(observed==expected and len(block)==n*4+len(rebuilds)+sum(expected.values()),'partial probe')
    ready=n==200 and len(rebuilds)==40 and stamp['wave']>=232
    check(point!='second' or not stamp['allowed'] or ready,'not ready for late probes')
    return dict(wave=stamp['wave'],sealed=len(block),counts={a:len(t) for a,t in main.items()},
                reconstructed=len(rebuilds),probes=sum(expected.values()),ready=ready,
                prefix165_sha256=sha(b''.join(original[:754])),head=stamp['anchor']['head'])


def assess(root,stream):
    path=root/'reg/hist02/plan.jsonl'
    plan=rows(path)
    first,second=[load(root/'journal'/name) for name in ('schedule-cut.json','terminal-cut.json')]
    anchor=load(root/'journal/hist02-165.json')
    check(anchor==dict(events=4096,head='be16074dc53755e0d7e535ebc1f318422727bc732b2a8155ca9f26447873ba62')
          and sum(p['wave']<=165 for p in plan)==754,'wrong recovery checkpoint')
    check(first['plan_sha256']==second['plan_sha256']==filehash(path)
          and 165<=first['wave']<=second['wave']<=240,'input history drift')
    for s in (first,second):
        check(s['anchor']==load(root/'journal'/f"hist02-{s['wave']:03}.json"),'bad stop anchor')
    return dict(first=membership(plan,stream,first,'first'),second=membership(plan,stream,second,'second'),
                anchor165=anchor,issues_by_check=0)


def local(root):
    # Обе копии читаются только после завершения обоих исходных процессов.
    first=(root/'work'/INITIAL/'sealed.jsonl').read_bytes()
    second=(root/'work'/SECOND/'sealed.jsonl').read_bytes()
    check(second.startswith(first) and len(first.splitlines())==load(root/'journal/schedule-cut.json')['sealed']
          and len(second.splitlines())==load(root/'journal/terminal-cut.json')['sealed'],'changed prefix')
    return assess(root,second)


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('--cuts-closed',action='store_true',required=True)
    a.parse_args()
    print(json.dumps(local(Path.cwd().resolve()),sort_keys=True))
