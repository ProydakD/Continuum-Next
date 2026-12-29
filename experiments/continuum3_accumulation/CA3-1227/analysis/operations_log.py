"""Дополнительные механические признаки обслуживания. Только закрытые трассы; не выводим содержание."""
from collections import Counter, defaultdict
from pathlib import Path
import argparse
import re
import sys
from facts import check, digest, emit, filehash, load, read_run, rows, sha, uniq

ROOT=Path.cwd()
sys.path.insert(0,str(ROOT/'lab'))
from common import physical, durable
from controls import _headings


def distinct(path):
    if not path:return None
    return digest(path)


def handoff(body,files,template,version):
    lines=body.splitlines(keepends=True)
    titles=_headings(lines)
    offsets=list(titles)+[len(lines)]
    active=[]
    for i,start in enumerate(titles):
        text=''.join(lines[start+1:offsets[i+1]])
        if re.sub('<!--.*?-->','',text,flags=re.S).strip():
            active.append(digest(titles[start]))
    return dict(note_bytes=len(body.encode()),note_sha256=sha(body.encode()),
                h_count=len(titles),h_nonblank=len(active),filled_core=len(set(active)&set(template)),
                repeats=len(titles)-len(set(titles.values())),
                exact_snapshot_mentioned=version in body,
                exact_source_paths=sum(1 for path in files if path in body),
                active_titles=sorted(set(active)))


def projection(folder,record,p,template,profile_folder):
    source=folder/'trace.jsonl'
    check(filehash(source)==record['artifacts']['trace.jsonl'],'trace drift')
    actual=rows(source)
    intro=actual[0]['body']
    check(intro['assignment']==record['id'] and digest(intro['visible'])==record['visible'],'wrong snapshot')
    events=[]
    filemap=intro['visible']
    seen_read=set()
    rereads=0
    early_version=p['snapshot']
    end=actual[-1]['body']
    off=None
    if end.get('status')=='timeout':
        off=end.get('reason')
        check(off in ('wall','action budget'),'unexpected cutoff')
    for s in record['calls']:
        name=s['name']
        if not s['memory']:
            if name in ('read_file','browse') and not s['error']:
                key=(name,s['params'])
                rereads+=int(key in seen_read)
                seen_read.add(key)
            continue
        args=actual[s['seq']]['body']['arguments']
        result=actual[s['done']]['body']['result']
        check(s['params']==digest(args) and s['returned']==digest(result),'action input drift')
        entry=dict(index=s['index'],name=name,kind=s['kind'],write=s['write_receipt'],error=s['error'],
                   params=s['params'],returned=s['returned'],query=distinct(args.get('query')))
        if name.startswith('handoff_'):
            entry.update(section=distinct(args.get('heading')),whole=name=='handoff_read' and 'heading' not in args)
            if not s['error'] and name=='handoff_search':
                entry.update(hits=len(result),sections=sorted({digest(z['heading']) for z in result}))
            if not s['error'] and name=='handoff_read':
                found=_headings(result.splitlines(keepends=True))
                entry.update(hits=int(bool(result.strip())),sections=sorted({digest(t) for t in found.values()}))
        elif name.startswith('mempalace_'):
            entry.update(room=distinct(args.get('room')),drawer=distinct(args.get('drawer_id')))
            if not s['error'] and name=='mempalace_search':
                hits=result.get('results') or []
                entry.update(hits=len(hits),strategy=args['candidate_strategy'],drawers=[
                      dict(key=digest(t['drawer_id']),matched=t.get('matched_via'),has_text=bool(t.get('text')))
                      for t in hits])
            if not s['error'] and name=='mempalace_get_drawer':
                entry['hits']=int(bool(result.get('content')))
        elif name in ('continuum_recall','continuum_context'):
            entry.update(version_matches=early_version==args.get('version'),conditions=digest(args.get('conditions')))
            if not s['error']:
                table=result.get('current',result)
                matches=table.get('matches') or []
                entry.update(hits=len(matches),tasks=[dict(key=digest(t['task_id']),claims=[
                    dict(action=w['action'],reasons=w['reasons'],has_text=bool(w.get('text')))
                    for w in t.get('claims',[])]) for t in matches])
        elif name=='continuum_remember' and not s['error']:
            path=args.get('source')
            entry.update(state=result.get('recorded_state'),created=bool(result.get('created')),
                         version_matches=early_version==args.get('project_version'),
                         path_in_snapshot=path in filemap,
                         source_digest_matches=path in filemap and filemap[path] in (args.get('sha256'),args.get('version')),
                         measured=bool(args.get('observation')),conditions=distinct(args.get('conditions')))
        elif name=='continuum_task':
            entry.update(op=s.get('op'))
        events.append(entry)
    note=None
    if p['arm']=='B' and not p['slot']:
        profile=profile_folder/p['id'][:20]
        check(sha(physical(profile))==record['physical_after'],'changed B snapshot')
        note=handoff((profile/'handoff.md').read_bytes().decode(),filemap,template,early_version)
    return dict(id=p['id'],step=p['step'],slot=p['slot'],arm=p['arm'],events=events,note=note,
                cutoff=off,identical_successful_source_calls=rereads)


def extract(root,run):
    _,obs,_=read_run(root,run)
    prefix=uniq(rows(root/'export'/run/'primary.jsonl'))
    plan=uniq(rows(root/'reg'/run/'plan.jsonl'))
    template=(root/'reg'/run/'engine/handoff.md').read_text('utf8')
    headings=[digest(title) for title in _headings(template.splitlines()).values()]
    check(len(headings)==6,'expected six sections')
    out=[]
    for r in obs:
        primary=prefix[r['id']]
        folder=root/primary['source']
        out.append(projection(folder,primary,plan[r['id']],headings,root/'raw'/run/'profiles'))
    return out


def summarize(root,run,obs):
    index=uniq(rows(root/'export'/run/'memory.jsonl'))
    primary=uniq(rows(root/'export'/run/'primary.jsonl'))
    check(set(index)==set(primary)=={r['id'] for r in obs},'memory coverage')
    groups=defaultdict(Counter)
    causes=defaultdict(Counter)
    notes=[]
    for r in obs:
        tag=r['role']+':'+r['arm']
        entry=index[r['id']]
        check(all(entry[k]==r[k] for k in ('step','slot','arm')),'wrong condition')
        calls=[c for c in primary[r['id']]['calls'] if c['memory']]
        check(len(entry['events'])==r['mem_calls']==len(calls),'unprojected call')
        check(bool(entry['cutoff'])==(r['status']=='timeout'),'unknown timing')
        g=groups[tag]
        g['n']+=1
        g['same_source_request']+=entry['identical_successful_source_calls']
        if entry['cutoff']:g[entry['cutoff']]+=1
        g['memory_not_called']+=not calls
        g['no_logical_change']+=not bool(r['logical_change'])
        g['no_write_receipt']+=not bool(r['mem_writes'])
        g['no_successful_read']+=not any(c['kind']=='read' and not c['error'] for c in calls)
        for event,c in zip(entry['events'],calls,strict=True):
            check(all(event[k]==c[k] for k in ('index','name','kind','error','params','returned'))
                  and event['write']==c['write_receipt'],'service projection drift')
            g['errors']+=event['error']
            if event['error']:continue
            if 'hits' in event:
                g['read_calls']+=1
                g['zero_hit_calls']+=event['hits']==0
                g['whole_B']+=event.get('whole',False)
                if event['name']=='mempalace_search':
                    check(event['strategy']=='union' and event['hits']==len(event['drawers']),'C query mismatch')
                    g['union_searches']+=1
                    g['union_hits']+=event['hits']
                if 'tasks' in event:
                    check(event['version_matches'] and len(event['tasks'])==event['hits'],'D read version')
                    all_actions=Counter()
                    for obj in event['tasks']:
                        for claim in obj['claims']:
                            all_actions[claim['action']]+=1
                            check(not claim['has_text'] or claim['action']=='use','past text without use')
                            causes[tag].update(claim['reasons'])
                    check(dict(all_actions)==c['actions'],'claim dispositions')
                    g['queries_with_use']+=bool(all_actions['use'])
                    g['queries_recheck_no_use']+=bool(all_actions['recheck'] and not all_actions['use'])
            if event['name']=='continuum_remember':
                g['remember']+=1
                g['proposals']+=event.get('state')=='proposed'
                g['observations']+=event.get('measured',False)
                g['registered_path']+=event.get('path_in_snapshot',False)
                g['current_hash']+=event.get('source_digest_matches',False)
            if event['kind']=='verify':
                g['explicit_verification']+=1
        note=entry['note']
        check(bool(note)==(r['arm']=='B' and not r['slot']),'wrong note status')
        if note:
            check(note['h_count']>=note['h_nonblank']>=note['filled_core'] and note['filled_core']<=6 and
                  note['note_bytes']==r['profile_bytes'],'B profile measurement')
            notes.append(dict(id=r['id'],step=r['step'],**note))
            g['note_has_path']+=bool(note['exact_source_paths'])
            g['note_has_snapshot']+=note['exact_snapshot_mentioned']
            g['all_six_nonempty']+=note['filled_core']==6
    return dict(series=groups,reasons=causes,markdown=notes)


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('runs',nargs='+')
    cli.add_argument('--compare',action='store_true')
    opt=cli.parse_args()
    for tag in opt.runs:
        check(tag in ('cal1','ref1','dev1','hist02','hist05'),'unknown series')
        dest=ROOT/'export'/tag/'memory.jsonl'
        buf=emit(extract(ROOT,tag))
        if dest.exists() or opt.compare:check(dest.read_bytes()==buf,'changed projection')
        else:durable(dest,buf)
        cfg,obs,_=read_run(ROOT,tag)
        report=summarize(ROOT,tag,obs)
        print(tag,len(obs),'B profiles',len(report['markdown']),'sha',sha(buf))
