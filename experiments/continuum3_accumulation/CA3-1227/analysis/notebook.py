"""Насколько авторы B поддерживали историю — три наблюдаемых признака, не смысловой балл."""
from collections import Counter
import argparse
from pathlib import Path
import re
import sys
ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':sys.path[:0]=[str(ROOT/'analysis'),str(ROOT/'lab')]
from common import physical
from facts import K,check,digest,emit,filehash,load,rows,sha,uniq

SIGNALS=('line','term','version')
HEX=re.compile('[0-9a-f]{64}')


def terms(body):
    return {digest(['word',m.lower()]) for m in re.findall(
        r'(?a)(?<![a-zA-Z_0-9-])[a-zA-Z_][a-zA-Z_0-9-]{3,63}(?![a-zA-Z_0-9-])',body)
        if len(re.findall('[A-Za-z]',m))>=2}


def lines(body):
    return {sha(s.encode()) for s in (line.strip() for line in body.splitlines())
            if len(s)>=32 and not s.startswith('#') and not re.fullmatch(r'<!--\s*-->',s)}


def materials(root,run):
    folder=root/'export'/run
    primary=uniq(rows(folder/'primary.jsonl'))
    stamp=load(folder/'attestation.json')
    check(filehash(folder/'primary.jsonl')==stamp['prefix_sha256'],'unsealed notebook trace')
    schedule=rows(root/'reg'/run/'plan.jsonl')
    plan=[p for p in schedule if p['id'] in primary and p['role']=='main' and p['arm']=='B']
    check([r['step'] for r in plan]==list(range(1,len(plan)+1)),'noncontinuous notebook')
    return primary,plan


def extract(root,lab,run):
    primary,plan=materials(root,run)
    engine=root/'reg'/run/'engine'
    baseline=(engine/'handoff.md').read_text('utf8')
    reader=(engine/'READER.txt').read_text('utf8').split('{{TOOLS_AND_WORKSPACE}}')[0]
    before,after=reader.split('{{VISIBLE_TASK}}')
    path=lab/'raw'/run
    watch=set()
    known_words=set()
    versions=[]
    for p in plan:
        rid=p['id']
        r=primary[rid]
        profile=path/'profiles'/rid[:20]
        prompt=path/'packets'/rid[:20]/'request.json'
        check(profile.resolve()==profile and sha(physical(profile))==r['physical_after'] and
              prompt.resolve()==prompt and filehash(prompt)==r['artifacts']['request.json'],'B drift')
        inv=load(prompt)['invitation']
        check(inv.startswith(before) and inv.count(after)==1,'template')
        task=inv[len(before):].split(after)[0]
        check(any(sha((task+e).encode())==p['task'] for e in ('','\n','\r\n')),'changed B requirement')
        note=(profile/'handoff.md').read_bytes().decode()
        words=terms(task)-terms(baseline)
        found=terms(note)
        # Отдельный список «уже наблюдали»: не повышать старое слово до нового.
        known_words.update(words)
        earlier=words & watch
        first=words & (found-watch)
        watch.update(found)
        versions.append(p['snapshot'])
        yield dict(id=rid,step=p['step'],sha256=sha(note.encode()),words=sorted(words),new=sorted(first),
                   term=sorted(found & known_words),earlier=sorted(earlier),line=sorted(lines(note)-lines(baseline)),
                   version=sorted({v for v in versions if v in note}))


def operation(p,notes,previous,events):
    writes=[e for e in events if e['write']]
    replaced=[e for e in writes if e['name']=='handoff_write']
    before=lambda t:any(e.get('whole') and not e['error'] and e['index']<t for e in events)
    changed=notes['sha256']!=previous['sha256']
    check(not changed or writes,'unexplained note update')
    old,new=set(previous['line']),set(notes['line'])
    versions=set(previous['version'])
    return dict(id=p['id'],step=p['step'],receipt=bool(writes),changed=changed,full=bool(replaced),
         writes=len(writes),full_writes=len(replaced),no_write=not writes,non_full_change=changed and not replaced,
         read_before=bool(writes and before(writes[0]['index'])),
         full_without_read=bool(replaced and not before(replaced[0]['index'])),
         eligible_full=bool(replaced and old),lost_all_lines=bool(replaced and old and not old & new),
         eligible_version=bool(replaced and versions),
         lost_all_versions=bool(replaced and versions and not versions.intersection(notes['version'])),
         common_long_lines=len(old & new),lines=len(new),prior_lines=len(old))


def inspect(row,p,trace,seen_words,seen_versions):
    check(row['id']==p['id']==trace['id'] and row['step']==p['step']==trace['step']
          and trace['note']['note_sha256']==row['sha256'],'B identity')
    for field in ('words','new','earlier',*SIGNALS):
        v=row[field]
        check(v==sorted(set(v)) and all(HEX.fullmatch(h) for h in v),'bad feature list')
    check((set(row['words']) & seen_words)<=set(row['earlier'])<=set(row['words']),'omitted earlier mention')
    check(set(row['new'])==set(row['words'])&(set(row['term'])-set(row['earlier'])),'term previously used')
    check(set(row['version'])<=seen_versions and (p['snapshot'] in row['version'])==
          trace['note']['exact_snapshot_mentioned'],'unissued basis')


def survival(history):
    n=len(history)
    counts=Counter(t for x in history for t in x['words'])
    holders={name:set(history[-1][name]) for name in SIGNALS}
    expose=[]
    for i in range(n-1,-1,-1):
        row=history[i]
        t=row['step']
        earlier=history[i-1]['line'] if i else []
        entry={'line':set(row['line'])-set(earlier),
               'term':{u for u in row['new'] if counts[u]==1},'version':set(row['version'])&{row['snapshot']}}
        outcome=dict(step=t,lag=n-t)
        for tag in SIGNALS:
            holders[tag].intersection_update(row[tag])
            outcome[tag]=dict(introduced=bool(entry[tag]),continuous=bool(entry[tag]&holders[tag]),
                              present=bool(entry[tag].intersection(history[-1][tag])))
        expose.append(outcome)
    return list(reversed(expose))


def report(root,run):
    folder=root/'export'/run
    _,plan=materials(root,run)
    memory=uniq(rows(folder/'memory.jsonl'))
    notes=rows(folder/'notebook.jsonl')
    check(len(notes)==len(plan) and len(notes)>0,'incomplete notes')
    operations=[]
    baseline=(root/'reg'/run/'engine/handoff.md').read_bytes()
    previous=dict(sha256=sha(baseline),line=[],version=[])
    observed=set()
    snapshots=set()
    for p,row in zip(plan,notes,strict=True):
        trace=memory[p['id']]
        snapshots.add(p['snapshot'])
        inspect(row,p,trace,observed,snapshots)
        row['snapshot']=p['snapshot']
        observed.update(row['term'])
        operations.append(operation(p,row,previous,trace['events']))
        previous=row
    result=[]
    left=0
    for end in sorted(set(k for k in K if k<=len(notes)) | {len(notes)}):
        steps=survival(notes[:end])
        by={}
        for band,select in [('all',lambda lag:True),('old',lambda lag:lag>10),
                            ('boundary',lambda lag:lag==10),('recent',lambda lag:lag<10)]:
            group=[q for q in steps if select(q['lag'])]
            by[band]=dict(n=len(group))
            for tag in SIGNALS:
                by[band][tag]={k:sum(int(r[tag][k]) for r in group) for k in ('introduced','continuous','present')}
        scopes={}
        for label,group in [('prefix',operations[:end]),('interval',operations[left:end])]:
            scopes[label]=dict(n=len(group),**{k:sum(r[k] for r in group) for k in group[0] if k not in ('id','step')})
        result.append(dict(k=end,marks=by,actions=scopes,steps=steps))
        left=end
    return dict(observed=len(notes),periods=result,operations=operations)


def local(root,lab,run):
    table=rows(root/'export'/run/'notebook.jsonl')
    check(table==list(extract(root,lab,run)),'changed B markers')
    return len(table)


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('run',choices=['dev1','hist02','hist05'])
    a.add_argument('--extract',action='store_true')
    cmd=a.parse_args()
    check(ROOT==Path.cwd() and sys.flags.isolated and sys.flags.dont_write_bytecode,'isolated original lab only')
    if cmd.extract:
        output=emit(extract(ROOT,ROOT,cmd.run))
        with (ROOT/'export'/cmd.run/'notebook.jsonl').open('xb') as f:f.write(output)
    result=report(ROOT,cmd.run)
    print(cmd.run,result['observed'],digest(result))
