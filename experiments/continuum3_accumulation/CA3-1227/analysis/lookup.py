"""Самостоятельная доступность на последних неизменяемых копиях; пересчёт не запускает MCP."""
from collections import Counter, defaultdict
from pathlib import Path
import re
from facts import EMPTY, check, digest, filehash, load, rows, sha, uniq

GROUPS=('B','C','D','D10','D0')
LEVEL={'dev1':25,'hist02':200,'hist05':200}
SHA=re.compile(r'[0-9a-f]{64}')


def query(text):
    prompt=' '.join(text.split())[:250]
    check(prompt,'empty lookup prompt')
    words=re.findall(r'(?a)\b[A-Za-z_][A-Za-z_0-9]{2,63}\b',prompt)
    return dict(P=prompt,I=max(words,key=len,default=prompt))


def frozen(root,run):
    n=LEVEL[run]
    folder=root/'export'/run
    primary=uniq(rows(folder/'primary.jsonl'))
    plan=uniq(rows(root/'reg'/run/'plan.jsonl'))
    stamp=load(folder/'attestation.json')
    check(stamp['complete'] and set(plan)==set(primary) and
          filehash(folder/'primary.jsonl')==stamp['prefix_sha256'],'lookup requires sealed history')
    links=uniq(rows(folder/'lineage.jsonl'))
    probes={}
    cards={}
    for rid,row in plan.items():
        if row['role']=='main' or (row['slot'] and row['step']==n):
            if row['arm']=='B':
                cards[(row['step'],row['slot'])]=dict(id=rid,task=row['task'],
                    targets=links[rid]['linked'] if row['slot'] else [row['step']])
        if row['step']==n and row['slot']==1 and row['arm'] in GROUPS:
            probes[row['arm']]=row
    check(len(cards)==n+8 and set(probes)==set(GROUPS),'last set incomplete')
    origin={}
    for arm,p in probes.items():
        r=primary[p['id']]
        links_at_entry=links[p['id']]
        parent=p['parent']
        value=primary[parent]['physical_after'] if parent else EMPTY
        check(value==r['physical_before'],'frozen profile mismatch')
        origin[arm]=dict(snapshot=p['snapshot'],parent=parent,physical=value,visible=r['visible'],
                         steps=links_at_entry['origin_steps'],markers=links_at_entry['start_markers'])
        for a in plan.values():
            if a['arm']==arm and a['slot'] and a['step']==n:
                rid=a['id']
                check(a['snapshot']==p['snapshot'] and a['parent']==parent and primary[rid]['physical_before']==value
                      and links[rid]['origin_steps']==origin[arm]['steps'] and
                      links[rid]['linked']==cards[(n,a['slot'])]['targets'],'probe history changed')
    check(len({x['visible'] for x in origin.values()})==1 and
          len({x['snapshot'] for x in origin.values()})==1,'input drift')
    return primary,plan,cards,origin


def protocol(n,cards,origin,info):
    expected=sorted(cards)
    check(set(info)=={'level','queries','arms'} and info['level']==n and set(info['arms'])==set(GROUPS),
          'lookup input scope')
    check(len(info['queries'])==len(expected),'missing queries')
    for (step,slot),row in zip(expected,info['queries']):
        check((step,slot)==(row['step'],row['slot']) and cards[(step,slot)]==row['source'] and
              set(row['phrases'])=={'P','I'} and all(SHA.fullmatch(x) for x in row['phrases'].values()),
              'query drift')
    for arm,d in info['arms'].items():
        mapping=d['by_id']
        check(d['start']==origin[arm] and len(mapping)==origin[arm]['markers'] and
              sorted(set(mapping.values()))==origin[arm]['steps'] and all(SHA.fullmatch(k) for k in mapping),
              'target map mismatch')
        check(all(0<s<=n and arm!='D0' and (arm!='D10' or n-s<10) for s in mapping.values()),
              'foreign address')


def request_order(info,arm):
    for q in info['queries']:
        for style in ('P','I'):
            yield dict(step=q['step'],slot=q['slot'],style=style,key=q['phrases'][style])
    if arm=='B':
        yield dict(step=0,slot=0,style='address',key=None)
    else:
        for key,s in sorted(info['arms'][arm]['by_id'].items()):
            yield dict(step=s,slot=0,style='address',key=key)


def valid(items,expected,arm):
    check(len(items)==len(expected),'missing or repeated calls')
    for row,req in zip(items,expected):
        check(row['request']==req and row['us']>=0 and row['bytes']>0 and
              SHA.fullmatch(row['input']) and SHA.fullmatch(row['response']),'wrong lookup order')
        hits=row['hits']
        if row['missing']:
            check(arm=='C' and req['style']=='address' and not hits and not row['error'],'unexpected missing item')
        check((not row['error'] or not hits) and (arm!='D0' or not hits),'unexpected data in empty profile')
        check(arm=='B' or len(hits)<=5,'more than five objects')
        check(len({x['id'] for x in hits})==len(hits),'duplicate lookup marker')
        for r in hits:
            flags=set(r['flags'])
            check(SHA.fullmatch(r['id']) and flags<={'text','recheck','conditions32','excluded'}
                  and ('conditions32' not in flags or 'recheck' in flags),'bad lookup projection')
            if not arm.startswith('D'):
                check(flags<={'text'},'misplaced action')
            if arm.startswith('D'):
                check('text' not in flags or r['authorized'],'unapproved text')


def events(info,arm,items):
    mapping=info['arms'][arm]['by_id']
    series=defaultdict(list)
    addressed=defaultdict(list)
    for row in items:
        req=row['request']
        if req['style']=='address':
            addressed[req['step']].append(row)
        else:
            series[req['step'],req['slot'],req['style']].append(row)
    for q in info['queries']:
        s,t=q['step'],q['slot']
        targets=q['source']['targets']
        if not t:
            buckets={'history':targets, ('old' if info['level']-s>10 else
                     'recent' if info['level']-s<10 else 'boundary'):targets}
        else:
            buckets={'last_probes':targets,'old_probes':[a for a in targets if info['level']-a>10]}
        for label,goals in buckets.items():
            if not goals:
                continue
            for style in ('P','I','address'):
                trials=(addressed[0] if arm=='B' else [u for k in goals for u in addressed[k]]) \
                    if style=='address' else series[s,t,style]
                matched=[]
                for x in trials:
                    for h in x['hits']:
                        key=h['id']
                        if mapping.get(key) not in goals:continue
                        if style!='address' or arm=='B' or key==x['request']['key']:matched.append(h)
                recorded=not set(goals).isdisjoint(mapping.values())
                check(style!='address' or bool(trials)==(arm=='B' or recorded),'incorrect address coverage')
                flags={kind for h in matched for kind in h['flags']}
                yield dict(arm=arm,style=style,group=label,step=s,slot=t,targets=goals,
                           marker=recorded,hit=bool(matched),flags=sorted(flags),
                           incomplete=any(u['error'] for u in trials))


def summarize(info,readings):
    out={}
    slices=defaultdict(list)
    for arm in GROUPS:
        ref,rep=readings[arm]
        requests=list(request_order(info,arm))
        for batch in (ref,rep):valid(batch,requests,arm)
        check([q['input'] for q in ref]==[q['input'] for q in rep],'observation query changed')
        stats=Counter()
        for first,second in zip(ref,rep):
            stats['same_response']+=first['response']==second['response']
            stats['same_projection']+=all(first[key]==second[key] for key in ('error','missing','hits'))
            stats['first_missing']+=first['missing']
            stats['second_missing']+=second['missing']
            stats['calls']+=1
            stats['first_errors']+=first['error']
            stats['second_errors']+=second['error']
            stats['us']+=first['us']+second['us']
            stats['bytes']+=first['bytes']+second['bytes']
            method=first['request']['style']
            stats[method+'_first_bytes']+=first['bytes']
            stats[method+'_first_us']+=first['us']
        stats['same_marker_set']=sum({h['id'] for h in a['hits']}=={h['id'] for h in b['hits']}
                                     for a,b in zip(ref,rep))
        stats['target_differences']=0
        for row,other in zip(events(info,arm,ref),events(info,arm,rep),strict=True):
            if row['group'] in ('history','last_probes'):
                stats['target_differences']+=row['hit']!=other['hit']
            row['repeat_hit']=other['hit']
            row['repeat_flags']=other['flags']
            row['repeat_incomplete']=other['incomplete']
            slices[(arm,row['group'],row['style'])].append(row)
        out[arm]=dict(stats)
    views=[]
    details=[]
    for (arm,group,style),history in sorted(slices.items()):
        n=len(history)
        have=sum(x['marker'] for x in history)
        hit=sum(x['hit'] for x in history)
        unknown=sum(x['incomplete'] and not x['hit'] for x in history)
        flags={k:sum(k in x['flags'] for x in history) for k in ('text','recheck','conditions32','excluded')}
        check(0<=hit<=have<=n and all(v<=hit for v in flags.values()),'numerator drift')
        details.extend(history)
        views.append(dict(arm=arm,group=group,style=style,n=n,marker=have,hit=hit,
                          unknown_if_no_hit=unknown,**flags))
    return dict(level=info['level'],reliability=out,series=views,
                completed_calls=sum(v['calls'] for v in out.values())*2),details


def read(root,run):
    folder=root/'export'/run/'lookup-v2'
    info=load(folder/'inputs.json')
    _,_,cards,origin=frozen(root,run)
    protocol(LEVEL[run],cards,origin,info)
    readings={}
    seals=uniq(rows(folder/'sessions.jsonl'),'key')
    check(len(seals)==len(GROUPS)*2,'session count')
    for arm in GROUPS:
        readings[arm]=[]
        for rep in (1,2):
            key=arm+'-'+str(rep)
            path=folder/(key+'.jsonl')
            s=seals[key]
            check(s['before']==s['after']==origin[arm]['physical'] and s['visible']==origin[arm]['visible']
                  and s['sha256']==filehash(path),'session changed')
            readings[arm].append(rows(path))
    return summarize(info,readings)
