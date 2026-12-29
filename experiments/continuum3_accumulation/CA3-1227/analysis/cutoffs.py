"""Разложение разрыва по истечению бюджета. Только уже состоявшиеся проверки."""
from collections import Counter,defaultdict
from facts import check,digest,filehash,load,rows,sha,uniq
from stats import pp


def timeline(calls,has_patch):
    """Проверка должна относиться к последней принятой инструментом редакции."""
    check([c['index'] for c in calls]==list(range(1,len(calls)+1)),'nonconsecutive operations')
    edits=[c for c in calls if c['name']=='edit_file' and not c['error']]
    check(not has_patch or edits,'patch without edit')
    final=edits[-1]['index'] if edits else None
    tests=[c for c in calls[final:] if c['name']=='run_checks'] if final and has_patch else []
    last=tests[-1] if tests else None
    state='no_patch' if not has_patch else 'no_check'
    if last:
        if last['error']:state='tool_error'
        else:
            check(type(last.get('failed')) is int and last['failed']>=0,'unrecorded test outcome')
            state='fail' if last['failed'] else 'ok'
    after=calls[last['index']:] if last else []
    memory=[c for c in after if c['memory']]
    tail=bool(state=='ok' and memory and len(after)==len(memory))
    return dict(patch=bool(has_patch),last_edit=final,last_check=last['index'] if last else None,
                visible=state,visible_ok=state=='ok',after_check=len(after),memory_after=len(memory),
                memory_tail=tail,tail_ms=sum(c['elapsed'] for c in memory) if tail else 0,
                tail_writes=sum(c['write_receipt'] for c in memory) if tail else 0)


def fingerprint(p,changed):
    return p['step'],p['slot'],p['snapshot'],p['task'],p['judge'],digest(changed)


def corroboration(assignment,proposal,others):
    """Точное совпадение, не исполнение недосданного и не оценка причинности."""
    actual=fingerprint(assignment,proposal['touched'])
    targets={}
    for name,value in proposal['comparisons'].items():
        check(name in ('reference','alternate','alternative') and value['exact']==(value['target_sha']==actual[-1]),
              'inconsistent comparison')
        if value['exact']:targets[name]=value['target_lines']
    yes=[]
    no=[]
    unknown=[]
    if proposal['touched']:
        for rid,first,repeat in others.get(actual,[]):
            if rid==assignment['id']:continue
            if (not repeat or not repeat['same'] or
                not repeat['checked_submission'] or repeat['verdict']['success']!=first):
                unknown.append(rid)
            elif first:yes.append(rid)
            else:no.append(rid)
    positive=bool(yes or targets)
    return dict(signature=actual[-1],targets=targets,verified_positive=sorted(yes),verified_negative=sorted(no),
                unverifiable=sorted(unknown),conflict=bool(positive and (no or unknown)),
                corroborated=bool(positive and not no and not unknown))


def difference(observed,partner):
    def side(arm):
        result={(x['step'],x['slot']):x for x in observed if x['arm']==arm}
        check(len(result)==sum(x['arm']==arm for x in observed),'duplicate arm')
        return result
    master=side('D')
    other=side(partner)
    net=0
    keyset=sorted(master.keys() & other.keys())
    counts=Counter()
    for pos in keyset:
        left,right=master[pos],other[pos]
        flags=left['timeout'],right['timeout']
        delta=left['accepted']-right['accepted']
        net+=delta
        if not any(flags):
            counts['completed_pairs']+=1
            counts['completed_balance']+=delta
        elif all(flags):
            check(not delta,'success at double cutoff')
            counts['both_at_limit']+=1
        else:
            side_='D' if flags[0] else 'other'
            cutoff=left if flags[0] else right
            check(not cutoff['accepted'],'accepted timeout')
            counts[side_+'_only']+=1
            if delta:
                counts[side_+'_lost']+=1
                for field in ('visible_ok','memory_tail','corroborated'):
                    counts[side_+'_lost_'+field]+=cutoff[field]
    check(counts['completed_balance']+counts['other_lost']-counts['D_lost']==net,'budget decomposition')
    return dict(pairs=len(keyset),net=net,points=pp(net,len(keyset)),counts=dict(counts))


def summarize(details):
    tags=defaultdict(Counter)
    paired=defaultdict(list)
    for x in details:
        role=x['role']
        arm=x['arm']
        if role in ('main','probe'):
            paired[role].append(x)
            if role=='probe':paired['probe:'+str(x['step'])].append(x)
        group=role+':'+arm+(':' if x['timeout'] else ':no_')+'timeout'
        total=tags[group]
        total['n']+=1
        total[x['visible']]+=1
        total['last_visible_ok_but_not_automatic']+=int(x['visible_ok'] and not x['automatic'])
        total['corroborated_and_ok']+=int(x['corroborated'] and x['visible_ok'])
        for name in ('accepted','patch','memory_tail','tail_writes','tail_ms','corroborated','conflict'):
            total[name]+=int(x[name])
        total['tail_with_write']+=bool(x['tail_writes'])
    effects={}
    for tag,group in paired.items():
        others=('B','A','C') if tag=='main' else ('B','A','C','D0','D10')
        effects[tag]={'D-'+peer:difference(group,peer) for peer in others}
    return dict(n=len(details),by_group=dict(tags),paired=effects)


def measure(root,run,records):
    folder=root/'export'/run
    original=uniq(rows(folder/'primary.jsonl'))
    similarity=uniq(rows(folder/'similarity.jsonl'))
    schedule=uniq(rows(root/'reg'/run/'plan.jsonl'))
    operation=uniq(rows(folder/'memory.jsonl'))
    repeated=uniq(rows(folder/'repeat.jsonl')) if (folder/'repeat.jsonl').exists() else {}
    check(set(original)==set(similarity)==set(operation)==set(uniq(records)),'cutoff coverage')
    peers=defaultdict(list)
    for x in records:
        rid=x['id']
        status=x['status']
        check(status in ('judged','refused','timeout'),'unresolved historical issuance')
        p=schedule[rid]
        if status=='judged':
            key=fingerprint(p,similarity[rid]['touched'])
            peers[key].append((rid,x['automatic'],repeated.get(rid)))
    detail=[]
    for x in records:
        rid=x['id']
        prop=similarity[rid]
        at_limit=x['status']=='timeout'
        check(not (at_limit and x['accepted']) and bool(operation[rid]['cutoff'])==at_limit,'invalid timeout')
        check(bool(x['patch_bytes'])==bool(prop['touched']),'residual patch mismatch')
        info=timeline(original[rid]['calls'],bool(prop['touched']))
        eq=corroboration(schedule[rid],prop,peers)
        summary={k:x[k] for k in ('id','step','slot','arm','role','status','automatic','accepted')}
        detail.append(dict(**summary,timeout=at_limit,cause=operation[rid]['cutoff'],**info,**eq))
    return summarize(detail),detail


def local(root,lab):
    folder=root/'export/hist02'
    source=uniq(rows(folder/'similarity.jsonl'))
    for measurement in rows(folder/'primary.jsonl'):
        rid=measurement['id']
        path=lab/'raw/hist02/packets'/rid[:20]/'changes.json'
        check(measurement['source']==path.parent.relative_to(lab).as_posix() and path.resolve()==path and
              filehash(path)==measurement['artifacts']['changes.json'],'unbound changed bytes')
        parts={key:sha(text.encode()) for key,text in load(path).items()}
        check(source[rid]['touched']==parts,'changed files disagreement')
    return len(source)
