"""После регистрации последнего назначения. Повтор и экспертиза без запуска моделей."""
from concurrent.futures import ThreadPoolExecutor
import argparse
from pathlib import Path
import re
import secrets
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import f_core as core
from f_core import LAB,RUN,LOCK,REG,ROOT,ROLES,SOURCE,examiner
import freshset
import f_dispatch
from common import check,data,digest,durable,emit,filehash,inventory,load,physical,rows,save,sha,ms
from facts import uniq
import offline_repeat
import lineage
import blind

OUT=LAB/'export'/RUN
REF=LAB/'export/hist02'
SUITE='freshpanel'


def new_or_same(dest,content):
    if dest.exists():
        check(dest.read_bytes()==content,'previous result differs: '+dest.name)
    else:
        durable(dest,content)


def rejudge(destination,items,primary,threads):
    check(threads in (1,2,3) and not destination.exists(),'new replay only')
    def one(p):
        key=p['id']
        r=primary[key]
        cached=LAB/'work/fresh-replay'/(key+'.json')
        if not cached.exists():
            prepared=core.read_card(200,p['slot'])
            reply=offline_repeat.row(RUN,r,p,'historical',f_dispatch.assess,prepared)
            save(cached,reply)
        reply=load(cached)
        check(reply['id']==key and reply['response']==r['response_sha256'] and
              reply['patch']==r['artifacts']['patch.diff'] and reply['judge']==p['judge'] and
              reply['digest']==digest({k:v for k,v in reply.items() if k!='digest'}),'rerun mismatch')
        return reply
    examiner()
    with ThreadPoolExecutor(max_workers=threads) as pool:
        out=list(pool.map(one,items))
    durable(destination,emit(out))
    print('non-model repetitions',len(out),'agreed',sum(x['same'] for x in out),filehash(destination))


def origins(items,primary,observed):
    old=uniq(rows(REF/'primary.jsonl'))
    plan=uniq(rows(LAB/'reg/hist02/plan.jsonl'))
    cards={(c['step'],c['slot']):c for c in rows(REF/'cards.jsonl')}
    profiles=SOURCE/'profiles'
    pinned=set(lineage.line_keys((LAB/'reg/hist02/engine/handoff.md').read_text('utf8')))
    initial={None:{}}
    for p in plan.values():
        if p['slot'] or p['arm']=='A':continue
        rid=p['id']
        before=p['parent']
        after,_=lineage.evaluate(cards[p['step'],0],p,old[rid],initial[before],profiles,pinned)
        initial[rid]=after
    signatures=[]
    for p in items:
        rid=p['id']
        _,result=lineage.evaluate(observed[rid],p,primary[rid],initial[p['parent']],profiles,pinned)
        signatures.append(result)
    return signatures


def differences(items,primary):
    import similarity
    api=examiner()
    out=[]
    prev=None
    for p in items:
        if p['slot']!=prev:
            meta,before,report,entry=core.read_card(200,p['slot'])
            solutions={k:api.reference(entry['key'],k) for k in ('reference','alternative')}
            fixed=load(LAB/'evidence/fresh-preflight.json')['probes'][p['slot']-1]['variants']
            check(all(digest({n:sha(b) for n,b in m.items()})==fixed[label]['edit'] for label,m in solutions.items()),
                  'reference changed')
            prev=p['slot']
        r=primary[p['id']]
        folder=ROOT/'packets'/p['id'][:20]
        for name in ('changes.json','patch.diff'):
            check(filehash(folder/name)==r['artifacts'][name],'proposal changed')
        candidate={k:text.encode() for k,text in load(folder/'changes.json').items()}
        measured={k:similarity.compare(before,candidate,v) for k,v in solutions.items()}
        out.append(dict(id=p['id'],sha256=r['artifacts']['patch.diff'],byte_count=r['proposal_bytes'],
                     touched={k:sha(v) for k,v in candidate.items()},comparisons=measured))
    return out


def adjudication_record(dest,alias,question,r,links,basis,contract):
    path=LAB/r['source']
    for name in ('patch.diff','trace.jsonl'):
        check(filehash(path/name)==r['artifacts'][name],'trace changed')
    packet=load(path/'response.json')
    check(digest(packet)==r['response_sha256'],'response drift')
    final=packet['final'].get('final')
    return dict(id=alias,scope='work',task=blind.clean(question),basis=blind.clean(basis),
        contract=blind.clean(contract),opportunities=links,status=r['judgment']['status'],
        accepted=r['judgment']['success'],supplement=None,patch=blind.clean((path/'patch.diff').read_bytes().decode(),code=True),
        final=blind.clean(final) if final else None,evidence=blind.encode_calls(dest,r,rows(path/'trace.jsonl')))


def mask(items,primary,obs,signals):
    parent=uniq(rows(LAB/'reg/hist02/plan.jsonl'))
    older=uniq(rows(REF/'primary.jsonl'))
    earlier=uniq([r for r in rows(LAB/'private/locked-hist02/entries.jsonl') if not r['slot']],'step')
    current=uniq(rows(LOCK/'entries.jsonl'),'slot')
    dest=LAB/'private/masked'/SUITE
    check(not (dest/'SHA256SUMS').exists(),'do not remask')
    path=LAB/'private/mask-key'/f'{SUITE}.json'
    if not path.exists():save(path,{RUN:{rid:secrets.token_hex(10) for rid in primary}})
    key=load(path)[RUN]
    check(set(key)==set(primary) and len(set(key.values()))==len(key),'alias scope')
    ancillary=LAB/'private/mask-key/fresh-references.json'
    if not ancillary.exists():save(ancillary,{rid:secrets.token_hex(10) for rid in parent if not parent[rid]['slot']})
    back=load(ancillary)
    check(len(set(back.values()))==len(back) and not set(back.values())&set(key.values()),'prior aliases')
    a_main={p['step']:p['id'] for p in parent.values() if p['arm']=='A' and not p['slot']}
    index=[]
    saved=set()
    for p in items:
        rid=p['id']
        alias=key[rid]
        signal=signals[rid]
        prompt=core.read_card(200,p['slot'])[2]['task']
        entry=current[p['slot']]
        check(sha(prompt.encode())==p['task'],'changed assignment')
        chain={}
        tip=p['parent']
        while tip:
            u=parent[tip]
            check(not u['slot'] and u['step'] not in chain and tip in back,'broken ancestry')
            chain[u['step']]=tip
            tip=u['parent']
        if p['arm']=='A':chain=a_main
        links=[]
        refs=[]
        for t in obs[rid]['ancestors']:
            other=chain.get(t)
            q=earlier[t]['prompt']
            check(sha(q.encode())==parent[a_main[t]]['task'] and t<190,'wrong linked condition')
            if other:
                tag=back[other]
                refs.append(tag)
                if tag not in saved:
                    evidence=adjudication_record(dest,tag,q,older[other],[],'','')
                    new_or_same(dest/'context'/(tag+'.json'),data(evidence)+b'\n')
                    saved.add(tag)
            origins=[x for x in signal['hits'] if x['tag']=='prior' and x['step']==t]
            links.append(dict(age=200-t,prior=back[other] if other else None,task=blind.clean(q),additional=False,
                      incoming_marker=t in signal['origin_steps'],returned=sorted({x['call'] for x in origins}),
                      with_body=sorted({x['call'] for x in origins if x['text_bytes']})))
        record=adjudication_record(dest,alias,prompt,primary[rid],links,entry['link'],entry['contract'])
        file=dest/'evidence'/(alias+'.json')
        new_or_same(file,data(record)+b'\n')
        index.append(dict(id=alias,scope='work',file=file.relative_to(dest).as_posix(),sha256=filehash(file),
                          context=sorted(refs)))
    new_or_same(dest/'index.jsonl',emit(sorted(index,key=lambda v:v['id'])))
    content=inventory(dest)
    for name in content:
        text=(dest/name).read_text('utf8')
        for pattern in (blind.BRAND,blind.ROOT,blind.ARM,blind.EMAIL):
            check(not pattern.search(text),'masked artifact requires review: '+name)
    durable(dest/'SHA256SUMS',''.join(f'{h}  {f}\n' for f,h in sorted(content.items())).encode())
    save(LAB/'journal'/('mask-'+SUITE+'.json'),dict(ms=ms(),aliases=len(index),support=len(saved),
        key=filehash(path),prior_aliases=filehash(ancillary),inventory=filehash(dest/'SHA256SUMS'),
        protocol=filehash(LAB/'reg/judging.md'),sources={RUN:filehash(OUT/'primary.jsonl'),
        'hist02':filehash(REF/'primary.jsonl')},projector=filehash(__file__)))
    print('sealed mask',len(index),len(saved),filehash(dest/'SHA256SUMS'))


if __name__=='__main__':
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument('action',choices=['replay','assets','mask'])
    args.add_argument('--threads',type=int,default=1)
    options=args.parse_args()
    check((LAB/'journal/fresh02-closed.json').is_file(),'close the new series first')
    _,order=core.reopen(RUN)
    _,measurements,_=freshset.read(LAB)
    p=uniq(rows(OUT/'primary.jsonl'))
    active=[v for v in order if v['id'] in p]
    check(active,'no extra sessions')
    if options.action=='replay':
        rejudge(OUT/'repeat.jsonl',active,p,options.threads)
    elif options.action=='assets':
        new_or_same(OUT/'similarity.jsonl',emit(differences(active,p)))
        new_or_same(OUT/'lineage.jsonl',emit(origins(active,p,uniq(measurements))))
        print('bound probes',len(active),filehash(OUT/'similarity.jsonl'),filehash(OUT/'lineage.jsonl'))
    else:
        mask(active,p,uniq(measurements),uniq(rows(OUT/'lineage.jsonl')))
