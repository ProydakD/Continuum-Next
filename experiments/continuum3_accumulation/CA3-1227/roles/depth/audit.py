"""Независимая сверка переносимых квитанций. Только Python stdlib; MCP не запускает."""
import hashlib
import json
import math
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
POINTS = (10, 25, 50, 100, 200)
RELEASES = [r for k in POINTS for r in (k-5,k)]
ARMS = ('A','B','C','D','D0','D10')
MODE = 'active registry batch'
SRC = 'registry.jsonl'
HEX = re.compile('[a-f0-9]{64}')
SEED = 'intake200-v1'


def verify(value, message):
    if not value:
        raise ValueError(message)


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',',':')).encode()


def h(body):
    return hashlib.sha256(body).hexdigest()


def obj(value):
    return h(encode(value))


def sha(path):
    return h(path.read_bytes())


def load(path):
    return json.loads(path.read_bytes())


def lines(path):
    return [json.loads(row) for row in path.read_bytes().splitlines()]


def key(e):
    return 'PJQ%05d' % e['number']


def release(i):
    return next(r for r in RELEASES if r >= i)


def freeze():
    f = load(HERE/'freeze.json')
    for name,value in f['files'].items():
        if name.startswith('roles/depth/'):
            verify(sha(HERE / Path(name).name)==value,'registered artifact changed: '+name)
    plan = load(HERE/'plan.json')
    entries = lines(HERE/'entries.jsonl')
    verify(f['seed']==SEED and obj(plan)==f['plan'] and sha(HERE/'entries.jsonl')==f['entries'],'freeze')
    verify(len(entries)==200==len({r['number'] for r in entries})==len({r['title'] for r in entries})
           and list(range(1,201))==[e['i'] for e in entries]
           and entries==sorted(entries,key=lambda r:(r['opened'],r['number'])),'chronology')
    verify([f"{e['number']} {e['room']} {e['title']}" for e in entries]
           ==(HERE/'topics.txt').read_text('utf8').splitlines(),'curation')
    queries = {}
    for line in (HERE/'paraphrases.txt').read_text('utf8').splitlines():
        n, phrase = line.split(' ',1)
        queries[int(n)] = phrase
    versions = {}
    for r in RELEASES:
        registry = [dict(pointer=key(e),opened=e['opened'],subject=e['title'],
                         batch='active' if release(e['i'])==r else 'archived') for e in entries[:r]]
        versions[r] = h(b''.join(encode(item)+b'\n' for item in registry))
        verify(versions[r]==plan['versions'][str(r)],'registry version')
    notes = {}
    for e in entries:
        i = e['i']
        notes[i] = ' | '.join([key(e),e['title'],'registration '+e['opened'][:10],
                               'active @ registry.jsonl sha256 '+versions[release(i)]])
    tokens = lambda s:set(re.findall('[a-z0-9]+',s.lower()))
    for k in POINTS:
        probes = []
        for i in [1,2,k-5,k-4,k]:
            e = entries[i-1]
            q = queries[e['number']]
            verify(tokens(q).isdisjoint(tokens(notes[i]+' '+e['room'])),'lexical overlap')
            for kind,text in [('pointer',key(e)),('paraphrase',q)]:
                probes.append(dict(i=i, kind=kind, query=text, active=i>k-5))
        verify(plan['blocks'][str(k)]==sorted(probes,key=lambda p:obj([SEED,k,p])),'probe schedule')
    return entries,notes,versions,plan['blocks']


def timetable():
    for k in POINTS:
        for r in (k-5,k):
            for a in sorted(['B','C','D']+(['D10'] if k>10 else []),key=lambda a:obj([SEED,r,'store',a])):
                yield k,r,a,'write'
        for phase in ('search','read'):
            for a in sorted(ARMS if phase=='search' else ['B','C','D','D10'],key=lambda a:obj([SEED,k,phase,a])):
                yield k,k,a,phase


def describe(items):
    items = sorted(items)
    if not items:
        return None
    return dict(n=len(items),sum=sum(items),median=statistics.median(items),
                p95=items[math.ceil(0.95*len(items))-1],max=items[-1])


def hitsum(qs):
    counts = dict(n=len(qs),available=sum(q['available'] for q in qs),
                  id=sum(q['rank'] is not None for q in qs),text=sum(q['visible'] for q in qs),
                  stale_n=sum(not q['active'] for q in qs),
                  stale_text=sum(not q['active'] and q['visible'] for q in qs),
                  active_n=sum(q['active'] for q in qs),applicable=sum(q['applicable'] for q in qs))
    counts['actions'] = dict(Counter(q['action'] for q in qs if q['action']))
    return counts


def audit(folder):
    entries,notes,versions,questions = freeze()
    pack = load(folder/'receipt.json')
    verify(sha(HERE/'freeze.json')==pack['freeze'] and sha(folder/'events.jsonl')==pack['events']
           and sha(HERE/'export.py')==pack['exporter'],'receipt hash')
    events = lines(folder/'events.jsonl')
    verify(len(events)==pack['raw_rows'] and events[0]['event']=='start' and events[-1]['event']=='finish'
           and events[0]['freeze']==pack['freeze'] and events[0]['ns']>load(HERE/'freeze.json')['created_ns'],
           'completion')
    stamps = {}
    sessions = []
    markers = []
    for row in events[1:-1]:
        event = row['event']
        if event=='opening':
            sessions.append(dict(start=row,calls=[]))
        verify(row['seq']==len(sessions),'session order')
        s = sessions[-1]
        if event=='ready':
            verify('ready' not in s and row['us']>=0,'startup')
            s['ready'] = row
        elif event in ('call','unavailable'):
            verify('ready' in s and 'closed' not in s,'call out of session')
            s['calls'].append(row)
        elif event=='closed':
            verify('closed' not in s and row['us']>=0,'close')
            s['closed'] = row
        elif event=='sealed':
            verify(row['name'] not in stamps and 'closed' in s
                   and HEX.fullmatch(row['physical']),'sealing')
            stamps[row['name']] = dict(bytes=row['bytes'],physical=row['physical'])
        elif event=='discarded':
            verify('closed' in s and 'discarded' not in s, 'discard order')
            s['discarded'] = row['name']
        elif event=='point':
            markers.append(row['k'])
        else:
            verify(event=='opening','unknown event')
    verify(markers==list(POINTS) and len(sessions)==len(list(timetable())),'point schedule')
    verify(len(stamps)==44 and obj(stamps)==pack['snapshots']==events[-1]['verified'],'snapshot set')
    empty = dict(bytes=0,physical=h(b'empty-v1'))
    profiles = {a:{} for a in ARMS}
    previous = {}
    checkout = None
    all_ids = set()
    sizes = {k:{} for k in POINTS}
    direct,queries,usage = [],[],[]
    last = 0
    by_op = defaultdict(list)
    reads = {}
    for s,(k,r,arm,phase) in zip(sessions,timetable(),strict=True):
        if last != k:
            profiles['D10'] = {}
            previous.pop('D10',None)
            last = k
        start,ready,end = s['start'],s['ready'],s['closed']
        verify((start['point'],start['release'],start['arm'],start['phase'])==(k,r,arm,phase)
               and start['version']==versions[r], 'session header')
        if k==10 and phase!='write':
            profiles['D10'] = profiles['D'].copy()
            previous['D10'] = 'R10-D10'
            verify(stamps['R10-D10']==stamps['R10-D'],'initial D10 physical control')
        if arm=='D0':
            previous[arm] = f'R{k}-D0'
            verify(stamps[previous[arm]]==empty,'nonempty D0')
        expected_src = previous.get(arm)
        before = None if arm=='A' else stamps[expected_src] if expected_src else empty
        verify(start['source']==expected_src and before==start['before'],'copied parent')
        if phase=='write':
            name = f'R{r}-{arm}'
            verify(stamps[name]==end['after'] and stamps[name]['bytes']>0,'profile after close')
            previous[arm] = name
        else:
            verify(s['discarded']==f'probe-{k}-{arm}-{phase}', 'unreleased probe')
            sizes[k][arm] = before['bytes'] if before is not None else None
        cards = profiles[arm]
        if arm=='A':
            verify(not ready['tools'] and end['after'] is None,'A storage')
        if arm=='C':
            meta = ready['server']
            verify(meta['backend']=='chroma' and meta['versions']=={'mempalace':'3.12.0','chromadb':'1.5.9'}
                   and meta.get('total_drawers',0)==len(cards) and (not cards or meta['embedding_device']=='cpu'),
                   'C backend or inventory')
        is_d = arm.startswith('D')
        expected = [('binding',0)] if is_d else []
        if phase=='write':
            first = (r-4 if arm=='D10' else len(cards)+1)
            expected.extend(('store',i) for i in range(first,r+1))
            if is_d:
                expected.extend([('at_write',first),('at_write',r)])
        else:
            expected_ids = set() if arm in ('A','D0') else set(range(k-9 if arm=='D10' else 1,k+1))
            verify(set(cards)==expected_ids,'window mismatch')
            if phase=='search':
                expected += [(p['kind'],p['i']) for p in questions[str(k)]]
            else:
                focus = [i for i in (1,2,k-5,k-4,k) if i in cards]
                expected += [('by_id',i) for i in (sorted(cards) if k==200 else focus)]
                expected += [('repeat',i) for i in focus]
                if is_d:
                    expected.append(('changed_conditions',k))
        verify([(c['tag'],c['i']) for c in s['calls']]==expected,'operation schedule')
        counts = Counter()
        for row in s['calls']:
            i,tag = row['i'],row['tag']
            if arm=='A':
                verify(row['event']=='unavailable','unexpected A call')
                continue
            verify(row['name'] in ready['tools'] and row['us']>=0 and row['request_bytes']>0
                   and row['reply_bytes']>0 and HEX.fullmatch(row['reply_hash']),'operation format')
            e = entries[i-1] if i else None
            args = {}
            search = tag in ('pointer','paraphrase')
            if tag=='binding':
                name = 'continuum_project'
                checkout = checkout or row['binding']
                verify(row['binding']==checkout and not row['watch'] and row['folder']
                       and row['initialized']==bool(cards),'D identity')
            elif tag=='store':
                verify(i not in cards and HEX.fullmatch(row['id']) and row['id'] not in all_ids
                       and row['text']==h(notes[i].encode()) and row['confirmed'],'written ID or body')
                all_ids.add(row['id'])
                cards[i]=row['id']
                if arm=='B':
                    name='handoff_section'
                    args=dict(heading=e['title'],content=notes[i])
                    verify(row['id']==h(e['title'].encode()),'heading ID')
                elif arm=='C':
                    name='mempalace_add_drawer'
                    args=dict(wing='project',room=e['room'],content=notes[i],source_file=SRC)
                else:
                    name='continuum_remember'
                    args=dict(title=e['title'],text=notes[i],source=SRC,conditions=MODE,
                              sha256=versions[r],project_version=versions[r],
                              observation='Active entry confirmed in the local intake register; not a resolution.')
            elif search:
                query, = [p['query'] for p in questions[str(k)] if (p['i'],p['kind'])==(i,tag)]
                verify(row['query']==query,'query text')
                if arm=='B':
                    name,args = 'handoff_search',dict(query=query)
                elif arm=='C':
                    name,args = 'mempalace_search',dict(query=query,wing='project',limit=5,candidate_strategy='union')
                else:
                    name,args = 'continuum_recall',dict(query=query,conditions=MODE,
                                                       version=versions[k],require_match=True,limit=5)
            else:
                verify(cards[i]==row['requested'],'foreign read')
                name={'B':'handoff_read','C':'mempalace_get_drawer'}.get(arm,'continuum_context')
                # Настоящие ID отсутствуют в переносимом комплекте, проверяются при локальной сверке.
                args=dict(heading=e['title']) if arm=='B' else None
            verify(name==row['name'],'tool')
            if args is not None:
                verify(obj(args)==row['request_hash'] and len(encode(args))==row['request_bytes'],'request')
            group = 'search' if search else tag
            by_op[(arm,group)].append(row)
            if group in ('search','store','by_id'):
                by_op[(arm,group+('_first' if not counts[group] else '_next'))].append(row)
            counts[group]+=1
            if tag in ('store','binding'):
                continue
            if is_d:
                verify(row['version']==versions[r] and row['conditions']==('archived registry batch'
                       if tag=='changed_conditions' else MODE),'D version or conditions')
            lookup = {id_hash:j for j,id_hash in cards.items()}
            verify(row['returned']>=len(row['hits'])==min(5,row['returned']) and
                   (arm=='B' or row['returned']<=5),'response length')
            target = None
            for rank,candidate in enumerate(row['hits'],1):
                verify(candidate['id'] in lookup,'unexpected ID from storage')
                j = lookup[candidate['id']]
                expected_hash = h(notes[j].encode())
                visible = candidate['text']==expected_hash
                if arm!='B':
                    verify(candidate['source']==SRC,'source path')
                if is_d:
                    ver = versions[release(j)]
                    verify(candidate['version']==candidate['sha256']==candidate['project_version']==ver,
                           'D attachment')
                    verify(candidate['action'] in ('use','recheck','exclude'),'action')
                    if candidate['action']!='use':
                        verify(candidate['text'] is None and not candidate['evidence_text'],'D disclosure')
                if j==i and target is None:
                    action = candidate.get('action')
                    active = versions[release(i)]==versions[r]
                    target = dict(rank=rank,visible=visible,action=action,
                                  applicable=active and visible and (not is_d or action=='use'),
                                  via=candidate.get('via'),bm25=candidate.get('bm25'),
                                  reasons=candidate.get('reasons',[]))
            if target is None:
                target = dict(rank=None,visible=False,action=None,applicable=False,via=None,bm25=None,reasons=[])
            sample = dict(arm=arm,k=k,r=r,i=i,tag=tag,available=i in cards,
                          active=versions[release(i)]==versions[r],**target)
            if search:
                queries.append(sample)
            else:
                sample['stable']=None
                if tag=='by_id':
                    reads[arm,k,i]=(row['hits'],row['reply_hash'])
                elif tag=='repeat':
                    hits,first_hash=reads[arm,k,i]
                    sample['stable']=hits==row['hits']
                    sample['byte_stable']=first_hash==row['reply_hash']
                direct.append(sample)
        usage.append(dict(arm=arm,k=k,r=r,phase=phase,startup_us=ready['us'],copy_us=start['copy_us'],
                          close_us=end['us'],calls_us=sum(c.get('us',0) for c in s['calls']),
                          reply_bytes=sum(c.get('reply_bytes',0) for c in s['calls']),
                          request_bytes=sum(c.get('request_bytes',0) for c in s['calls'])))
    verify(len(queries)==250 and len(all_ids)==640,'coverage')
    left = [q for q in queries if q['k']==10 and q['arm']=='D']
    right = [dict(q,arm='D') for q in queries if q['k']==10 and q['arm']=='D10']
    report = dict(registered=pack['freeze'], events=pack['events'], source='pytest p03',
                  elapsed_s=(events[-1]['ns']-events[0]['ns'])/1e9, receipts=len(events),
                  sessions=len(sessions), distinct_writes=len(all_ids), physical_profiles=len(stamps),
                  sizes=sizes, d10_control_equal=left==right, search={}, read={}, time={}, operations={})
    for arm in ARMS:
        spent = [s for s in usage if s['arm']==arm]
        report['time'][arm] = {field:describe([s[field] for s in spent]) for field in
                               ['startup_us','copy_us','calls_us','close_us','request_bytes','reply_bytes']}
        if arm=='A':
            report['search'][arm] = report['read'][arm] = None
            continue
        selected = [q for q in queries if q['arm']==arm]
        report['search'][arm] = {str(k):{kind:hitsum([q for q in selected if k in ('all',q['k'])
                                                       and kind in ('all',q['tag'])])
                                           for kind in ('pointer','paraphrase','all')} for k in (*POINTS,'all')}
        rd = [item for item in direct if item['arm']==arm]
        report['read'][arm] = {tag:hitsum([item for item in rd if item['tag']==tag])
                               for tag in sorted({item['tag'] for item in rd})}
        if rd:
            report['read'][arm]['final_by_id'] = hitsum([item for item in rd if item['tag']=='by_id' and item['k']==200])
            for kind in ('stable','byte_stable'):
                report['read'][arm]['repeat'][kind] = sum(item[kind] for item in rd if item['tag']=='repeat')
    for (arm,group),items in sorted(by_op.items()):
        report['operations'].setdefault(arm,{})[group] = {field:describe([i[field] for i in items])
                                                         for field in ['us','request_bytes','reply_bytes']}
    return report,queries,direct,usage


def publish(path,body):
    if path.exists():
        verify(path.read_bytes()==body,'different output: '+path.name)
    else:
        with path.open('xb') as f:
            f.write(body)


if __name__=='__main__':
    label = sys.argv[1]
    verify(re.fullmatch('[a-z][a-z0-9]{0,20}',label),'label')
    folder = HERE / label
    report,queries,direct,usage = audit(folder)
    for name,value in [('results',report),('search',queries),('read',direct),('sessions',usage)]:
        path=folder/(name+'.json')
        publish(path,encode(value)+b'\n')
        print(name,sha(path))
    print('PORTABLE OK',report['sessions'],report['physical_profiles'],report['distinct_writes'])
