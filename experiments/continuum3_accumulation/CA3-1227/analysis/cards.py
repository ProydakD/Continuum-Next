"""Переносимая опись, без содержимого карточек, решений и закрытых проверок."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path('lab').resolve()))
from common import load,rows,filehash,sha,digest,check,save,durable,emit,ms,inventory

PROJ={'hist02':'p02','hist05':'p05','reserve02':'r02'}


def output(path,blob,compare):
    if compare:check(path.read_bytes()==blob,'different cards: '+str(path))
    else:durable(path,blob)


def dev(run,cases):
    config=load(Path('reg')/run/'design.json')
    mode=config['mode']
    for case in cases:
        k,s=case['step'],case['slot']
        p=Path('private/oracle')/(f'cases/{k:03}-{s}' if mode=='dev' else 'controls/'+mode)
        m=load(p/'meta.json')
        check(all(m[f]==case[f] for f in ('task','snapshot','judge')),'dev mismatch')
        check(filehash(p/'task.txt')==m['task'] and inventory(p/'visible')==m['visible'],'changed dev card')
        a=m.get('ancestor_steps',[])
        profile={field:m.get(field) for field in ('license','pre_rev','next_rev','origin_url','historical_or_authored',
                       'requirement_existed_before_solution','environment_digest','visible_tools_digest')}
        rec=dict(**case,**profile,run=run,age=max((k-i for i in a),default=None),ancestors=a,
                 file_count=len(m['visible']),bytes=sum((p/'visible'/n).stat().st_size for n in m['visible']),
                 local=p.as_posix(),provenance=filehash(p/'meta.json'),basis_sha256=digest(m.get('basis')),
                 visible=digest(m['visible']),review='roles/oracle/README.md',control=(mode!='dev'))
        yield rec


def full(run,folder,cases,compare):
    proj=PROJ[run]
    directory=Path('private/preflight')/proj/'all1'
    measures=rows(directory/'measurements.jsonl')
    entries=rows(directory/'entries.jsonl')
    registered=run!='reserve02'
    source=Path('private/corpus')/proj
    if registered:
        hidden=Path('private')/('locked-'+run)
        check(entries==rows(hidden/'entries.jsonl'),'wrong admitted order')
        meta=rows(hidden/'metadata.jsonl')
        check(load(hidden/'gate.json')['input_fingerprint']==digest(load('reg/'+run+'/protocol.json')['inputs']),
              'sources changed during admission')
    else:
        cases=[{k:m[k] for k in ('step','slot','task','judge','snapshot')}|
                  {'stratum':e['stratum'],'project':proj} for e,m in zip(entries,measures,strict=True)]
        check(sha(emit(cases))==load(directory/'summary.json')['cases_hash'],'diagnostic mismatch')
    urls={x['id']:x for x in rows(source/'deduplicated.jsonl')}
    history=rows(source/'history.jsonl')
    mains=[x for x in entries if not x['slot']]
    transitions=[]
    check(len(mains)==200 and len(entries)==240,'missing tasks')
    for i,(e,m,c) in enumerate(zip(entries,measures,cases,strict=True)):
        k=e['step']
        a=e['ancestors']
        check((e['key'],e['step'],e['slot'])==(m['key'],m['step'],m['slot']) and c['stratum']==e['stratum']
              and all(c[f]==m[f] for f in ('task','snapshot','judge','step','slot')),'case mismatch')
        if registered:
            check(meta[i]['card_hash']==m['card_hash'] and meta[i]['entry_hash']==digest(e) and
                  digest(meta[i]['visible'])==m['visible'],'changed admission')
        base=mains[k-1]
        repo=urls[base['key']]['origin_url'].split('/commit/')[0]
        record=dict(**c,run=run,age=max((k-n for n in a),default=None),ancestors=a,bytes=m['bytes'],
                    file_count=m['files'],visible=m['visible'],key=e['key'],pre_rev=e['pre_rev'],license='MIT',
                    next_rev=None if e['slot'] else e['next_rev'],metadata=m['card_hash'],entry=digest(e),
                    provenance=e['proof'],basis_sha256=digest(e.get('link',e.get('lineage'))),
                    local=f'{directory.as_posix()}/entries.jsonl:{i+1}',
                    review=f"roles/{'probes' if e['slot'] else 'chronology'}_{proj}/README.md",
                    historical_or_authored='authored_probe' if e['slot'] else 'historical_issue',admitted=registered,
                    origin_url=(repo+'/tree/'+e['pre_rev']) if e['slot'] else repo+'/issues/'+str(e['issue']))
        if not e['slot']:
            original=urls[e['key']]
            check(e['next_rev']==original['next_rev'] and original['license']=='MIT','incorrect solution version')
            lo=e['history_index']
            hi=mains[k]['history_index'] if k<200 else lo+1
            arc=history[lo:hi]
            check(arc[0]['parents'][0]==e['pre_rev'] and arc[0]['rev']==e['next_rev'] and
                  arc[-1]['rev']==(mains[k]['pre_rev'] if k<200 else e['next_rev']),'wrong transition')
            transitions.append(dict(step=k,pre=e['pre_rev'],target=e['next_rev'],after=arc[-1]['rev'],
                      intervening=[x['rev'] for x in arc[1:]],commit_time=arc[0]['ct'],
                      digests=digest([[x['rev'],x['tree'],x['parents'],x['ct']] for x in arc])))
            record.update(archive=e['opening'],issue=e['issue'],opening_hour=e['opening_hour'],
                   earliest_git=e['earliest_git'],issue_precedes_observed_git=e['opening_hour']+3600<=e['earliest_git'],
                   requirement_existed_before_solution=None,clarified=e['clarified'],source_files=e['source_paths'],
                   pr_status=e.get('pr_check'),title_sha256=e['title_sha256'],body_sha256=e['body_sha256'],
                   historical_patch_sha256=e['patch_sha256'],visible_original=e['original'],
                   target_url=original['origin_url'],commit_index=lo,gap=hi-lo-1)
        yield record
    output(folder/'transitions.jsonl',emit(transitions),compare)


def main(run,compare):
    folder=Path('export')/run
    cases=[] if run=='reserve02' else rows(Path('reg')/run/'cases.jsonl')
    cards=list(full(run,folder,cases,compare) if run in PROJ else dev(run,cases))
    out=emit(cards)
    output(folder/'cards.jsonl',out,compare)
    print(run,len(cards),sha(out))


if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('run',choices=['dev1','cal1','ref1',*PROJ],nargs='+')
    a.add_argument('--compare',action='store_true')
    opt=a.parse_args()
    for r in opt.run:main(r,opt.compare)
