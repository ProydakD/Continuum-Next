"""После закрытия: сходство сдачи с доступными правильными реализациями, а не с другими ответами."""
import argparse
from collections import Counter
import difflib
import importlib
from pathlib import Path
import sys
import witness
from probe_scope import witnesses
import plan
from common import load,rows,filehash,sha,digest,check,save,durable,emit,ms,inventory
from facts import read_run,uniq

ROOT=Path.cwd()


def delta(before,edits):
    marks=Counter()
    for path,after in edits.items():
        src=before[path].decode('utf8').splitlines(keepends=True)
        dst=after.decode('utf8').splitlines(keepends=True)
        for tag,i,j,k,l in difflib.SequenceMatcher(None,src,dst).get_opcodes():
            if tag=='equal':continue
            for sign,chunk in [('-',src[i:j]),('+',dst[k:l])]:
                marks.update((path,sign,line.rstrip('\r\n')) for line in chunk if line.strip())
    return marks


def compare(before,left,right):
    x,y=delta(before,left),delta(before,right)
    common=(x&y).total()
    union=(x|y).total()
    return dict(exact=left==right,requested_lines=x.total(),target_lines=y.total(),
           intersection=common,union=union,jaccard=common/union if union else None,
           target_sha=digest({k:sha(v) for k,v in right.items()}))


def dev_case(mode,t,s):
    folder=Path('private/oracle')/(f'cases/{t:03}-{s}' if mode=='dev' else 'controls/'+mode)
    before={'streams.py':(folder/'visible'/'streams.py').read_bytes()}
    variants={}
    if mode!='refusal':
        m=load(folder/'meta.json')
        for label in ('reference','alternative'):
            code=(folder/label/'streams.py').read_bytes()
            check(m['implementation_sha256'][label]==sha(code),'unexpected oracle')
            variants[label]={'streams.py':code}
    return before,variants


def calculate(run):
    d,obs,pending=read_run(ROOT,run)
    folder=Path('export')/run
    primary=uniq(rows(folder/'primary.jsonl'))
    cases={(e['step'],e['slot']):e for e in rows(folder/'cards.jsonl')}
    hist=d['mode']=='historical'
    store=None
    if hist:
        project=d['projects'][0]
        plan.import_project(project)
        bridge,helper=witness.resolved(project)
        store=helper.bench.Store() if project=='p02' else None
        probes=witnesses(project,plan.MODS['probes'])
    last=None
    out=[]
    try:
        for i,row in enumerate(obs):
            pos=(row['step'],row['slot'])
            if pos!=last:
                card=cases[pos]
                if not hist:
                    before,solutions=dev_case(d['mode'],*pos)
                else:
                    key=card['key']
                    if pos[1]:
                        before=plan.MODS['probes'].visible(key)
                        solutions=dict(probes(key,before))
                    else:
                        before=bridge.visible(key)
                        solutions={'reference':witness.arm_changes(project,helper,store,key)['reference']}
                        test=load(f"evidence/witness-{project}-bridge1/{pos[0]:03}-reference.json")
                        check(test['ok'] and test['trial']['edit']==digest({k:sha(v) for k,v in
                              solutions['reference'].items()}),'witness drift')
                    check(digest({k:sha(v) for k,v in before.items()})==card['visible'],'baseline changed')
                last=pos
            r=primary[row['id']]
            f=Path(r['source'])
            if hist:
                check(r['artifacts']['changes.json']==filehash(f/'changes.json'),'changed candidate')
                candidate={k:text.encode() for k,text in load(f/'changes.json').items()}
            else:
                code=(f/'streams.py').read_bytes()
                check(r['artifacts']['streams.py']==sha(code),'changed solution')
                candidate={'streams.py':code} if code!=before['streams.py'] else {}
            check(r['artifacts']['patch.diff']==filehash(f/'patch.diff'),'patch changed')
            similarity={k:compare(before,candidate,v) for k,v in solutions.items()}
            out.append(dict(id=row['id'],sha256=r['artifacts']['patch.diff'],byte_count=r['proposal_bytes'],
                     touched={k:sha(v) for k,v in candidate.items()},comparisons=similarity))
            if (i+1)%100==0:print('paired',i+1,flush=True)
    finally:
        if store:store.close()
    return out


if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('run')
    a.add_argument('--compare',action='store_true')
    opt=a.parse_args()
    buf=emit(calculate(opt.run))
    out=Path('export')/opt.run/'similarity.jsonl'
    if opt.compare:check(out.read_bytes()==buf,'changed similarity')
    else:durable(out,buf)
    print(opt.run,'similarity',sha(buf))
