"""Допуск независимых проб S200 по закрытым условиям. Без выдачи."""
import argparse
import datetime as dt
from difflib import SequenceMatcher
from pathlib import Path
import re
import shutil
import sys
import time
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parent))
import f_core as core
from f_core import LAB,RUN,LOCK,REG,ROOT,ROLES,SOURCE,examiner
import freshset
import plan
import actions
from common import check,data,digest,durable,emit,filehash,inventory,load,physical,rows,save,sha
from f_ledger import Ledger
from facts import REQUEST,uniq
from integrity import sums


def words(s):
    return re.findall(r'\w+',s.casefold())


def old_tasks():
    directory=LAB/'roles/probes_p02'
    sys.path.insert(0,str(directory))
    import probes
    check(Path(probes.__file__).resolve()==directory/'probes.py','old input provider')
    entries=rows(LAB/'private/locked-hist02/entries.jsonl')
    cards=rows(LAB/'export/hist02/cards.jsonl')
    out=[]
    for e,c in zip(entries,cards,strict=True):
        task=probes.describe(e['key'])['task'] if e['slot'] else e['prompt']
        check(sha(task.encode())==c['task'],'old input binding')
        out.append(dict(step=c['step'],slot=c['slot'],series='original',words=words(task)))
    check(len(out)==240,'source scope')
    return out


def qualify(smoke):
    import witness
    import preflight
    prior=old_tasks()
    snap,_=freshset.terminal(LAB)
    last=rows(LAB/'private/locked-hist02/entries.jsonl')[-1]
    inputs=rows(ROLES/'cards.jsonl')
    links=uniq(rows(LAB/'private/fresh_p02/links.jsonl'),'slot')
    api=examiner()
    check(len(inputs)==len(links)==8 and list(api.keys())==[x['key'] for x in inputs],'provider list')
    entries=[]
    metadata=[]
    cards=[]
    proof=[]
    for s,(item,kind) in enumerate(zip(inputs,freshset.KIND,strict=True),1):
        key=item['key']
        ancestors=item['ancestors']
        check((item['step'],item['slot'],item['stratum'])==(200,s,kind) and
              len(ancestors)==len(set(ancestors)) and (not ancestors)==(s>6) and
              all(type(k)==int and 1<=k<190 for k in ancestors),'class and lag')
        link=links[s]
        check(link['link'] and link['contract'],'missing relationship')
        entry=dict(step=200,slot=s,key=key,ancestors=ancestors,stratum=kind,link=link['link'],
                   contract=link['contract'],pre_rev=last['pre_rev'],next_rev=last['next_rev'])
        meta,files,report=plan.metadata(entry)
        check(meta['snapshot']==snap and report['license'].upper().startswith('MIT') and
              all(item[k]==meta[k] for k in ('task','judge')),'wrong frozen probe input')
        question=report['task']
        check(not preflight.TAG.search(question) and all(not any(preflight.filtered(b)) for b in
              [question.encode(),report['hints'].encode(),*files.values()]),'task/input privacy review needed')
        current=words(question)
        ratios=[SequenceMatcher(None,v['words'],current,autojunk=False).ratio() for v in prior]
        j=max(range(len(prior)),key=ratios.__getitem__)
        closest={k:prior[j][k] for k in ('series','step','slot')}
        closest['word_similarity']=ratios[j]
        check(ratios[j]<.9,'review near-identical wording; no automatic release')
        prior.append(dict(step=200,slot=s,series='fresh',words=current))
        smoke_hash=None
        if smoke:
            visible={n:v.decode() for n,v in files.items()}
            copy=actions.Copy(visible,report['allowed'],SimpleNamespace(tools=[]),
                       lambda changes,extra:api.public(key,changes,extra))
            action=copy.dispatch('run_checks',{})
            check(action.get('ok') is True,'visible smoke did not pass')
            smoke_hash=digest(action)
        variants={}
        for label in ('reference','alternative','wrong'):
            edits=api.reference(key,label)
            proof_=witness.example(api,dict(key=key,base_prompt=meta['task']),edits,report)
            check(proof_['scope_ok'] and proof_['lines']<=220 and proof_['files']<=5,'edit out of scope')
            variants[label]=dict(**proof_,edit=digest({k:sha(v) for k,v in edits.items()}))
        check(len({r['edit'] for r in variants.values()})==3,'variants not distinct')
        proof.append(dict(slot=s,closest=closest,smoke=smoke_hash,variants=variants))
        entries.append(entry)
        metadata.append(meta)
        cards.append(dict(run=RUN,project='p02',step=200,slot=s,key=key,stratum=kind,task=meta['task'],
                    judge=meta['judge'],snapshot=snap,ancestors=ancestors,age=min((200-x for x in ancestors),default=None),
                    historical_or_authored='authored_probe',license=report['license'],pre_rev=last['pre_rev'],
                    next_rev=None,visible=digest(meta['visible']),bytes=sum(map(len,files.values())),file_count=len(files),
                    basis_sha256=digest(link),metadata=meta['card_hash'],entry=meta['entry_hash'],
                    review='roles/fresh_p02/README.md',admitted=True))
    return entries,metadata,cards,proof


def freeze():
    check(not REG.exists() and not LOCK.exists() and not ROOT.exists(),'do not replace registry')
    entries,metadata,cards,proof=qualify(True)
    snap,parents=freshset.terminal(LAB)
    study=LAB/'export/fresh02'
    inputs=['journal/freeze-hist02.json','journal/fresh-design.json','reg/fresh.md',
            'reg/rates.json','reg/judging.md','reg/mask.md','roles/fresh_p02/SHA256SUMS',
            'analysis/freshset.py','tests/test_fresh.py','bin/fresh_build.py','analysis/witness.py',
            'analysis/preflight.py','analysis/facts.py','analysis/stats.py']
    refs={f:filehash(LAB/f) for f in inputs}
    design=dict(stage='dev',run=RUN,mode='historical',projects=['p02'],scope='secondary_terminal_sample_only',
          origin=refs['journal/freeze-hist02.json'],sources=parents,snapshot=snap,settings=REQUEST,
          cap=dict(actions=actions.LIMIT,seconds=actions.WALL,files=actions.PATCH_FILES,lines=actions.PATCH_LINES),
          cost_basis='shadow-v1-full-cost-unavailable',arms=list(freshset.ARMS),seed=274200)
    save(LAB/'evidence/fresh-preflight.json',dict(probes=proof,visible=cards[0]['visible'],snapshot=snap))
    refs['evidence/fresh-preflight.json']=filehash(LAB/'evidence/fresh-preflight.json')
    durable(LOCK/'entries.jsonl',emit(entries))
    durable(LOCK/'metadata.jsonl',emit(metadata))
    durable(study/'cards.jsonl',emit(cards))
    save(REG/'design.json',design)
    protocol=dict(inputs=refs,local=inventory(LOCK),card_sha256=filehash(study/'cards.jsonl'),
                  design=filehash(REG/'design.json'))
    save(REG/'protocol.json',protocol)
    order=freshset.schedule(cards,parents,digest(protocol))
    durable(REG/'plan.jsonl',emit(order))
    shutil.copytree(core.ENGINE,REG/'engine')
    anchor=dict(run=RUN,utc=dt.datetime.now(dt.timezone.utc).isoformat(),files=inventory(REG),
                plan=sha(emit(order)),cards=protocol['card_sha256'])
    save(LAB/'journal/freeze-fresh02.json',anchor)
    freshset.registration(LAB)
    ROOT.mkdir()
    with Ledger(ROOT/'ledger.sqlite',order) as log:
        save(LAB/'journal/fresh02-000.json',log.anchor())
        durable(ROOT/'sealed.jsonl',emit(log.results()))
    print('fresh02 frozen',len(order),'plan',anchor['plan'],flush=True)


def import_endpoints():
    """В журнал не входят прежние результаты; копируются только четыре конечных профиля."""
    _,order=core.reopen(RUN)
    check(not (LAB/'journal/fresh-admit.json').exists(),'do not repeat admission')
    check(not (LAB/'journal/fresh02-001.json').exists() and not (LAB/'journal/fresh02-closed.json').exists(),
          'planned state only')
    with Ledger(ROOT/'ledger.sqlite',order,anchor=load(LAB/'journal/fresh02-000.json'),resume=True) as log:
        check(all(log.state(p['id'])=='planned' for p in order),'already issued')
    src=freshset.sources(LAB)
    actual=inventory(SOURCE/'checkout')
    meta=rows(LOCK/'metadata.jsonl')
    check(all(c['visible']==actual for c in meta),'terminal visible state required')
    check(shutil.disk_usage(ROOT).free>=20*(2**30),'insufficient disk')
    for rid,v in src['artifacts'].items():
        old=SOURCE/'profiles'/rid[:20]
        dest=ROOT/'profiles'/rid[:20]
        check(old.resolve()==old and dest.resolve()==dest and sha(physical(old))==v['physical_after'],
              'terminal profile drift')
        if not dest.exists():
            shutil.copytree(old,dest)
        check(physical(old)==physical(dest) and sha(physical(dest))==v['physical_after'],'broken copy')
    path=LAB/'journal/fresh-parents.json'
    if not path.exists():save(path,src)
    check(load(path)==src,'origin facts changed')
    for rid in src['artifacts']:
        core.origin(rid,physical(ROOT/'profiles'/rid[:20]))
    print('S200 verified, original unchanged. Four endpoint copies. No model calls.',filehash(path))


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('mode',choices=('check','freeze','import-endpoints'))
    arg=a.parse_args()
    check(sys.flags.isolated and sys.flags.dont_write_bytecode and sys.flags.utf8_mode and __debug__,'-IB -X utf8')
    if arg.mode=='freeze':
        check(core.ENGINE==LAB/'fresh' and not (LAB/'journal/schedule-cut.json').exists(),
              'initial pre-disclosure registration required')
        freeze()
    elif arg.mode=='import-endpoints':import_endpoints()
    else:
        entries,metadata,cards,proof=qualify(False)
        snap,parents=freshset.terminal(LAB)
        freshset.check_plan(freshset.schedule(cards,parents,digest('qualification-only')))
        for x in proof:print(x['slot'],x['closest'],{k:v['lines'] for k,v in x['variants'].items()})
