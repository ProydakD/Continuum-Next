"""Проверка старого неизменного судьи на заданном позднем срезе. Без модели, только офлайн Docker."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
if __name__=='__main__':sys.path.insert(0,str(ROOT/'analysis'))
from facts import check,data,digest,filehash,load,parse,rows,sha,uniq
from compatibility import coordinate,expected_inputs,classify,score_controls,assess_repeat
from retention import reference_match,save_once


def kit():
    """Импорт только проверенного локального моста. Исходники проекта остаются байтами."""
    from probe_scope import witnesses,plan
    gate=load(ROOT/'journal/freeze-hist02.json')
    protocol=load(ROOT/'reg/hist02/protocol.json')
    check(filehash(ROOT/'reg/hist02/protocol.json')==gate['files']['protocol.json'],'changed registration')
    for k,h in protocol['inputs'].items():
        if k.startswith(('roles/probes_p02/','roles/bridge_p02/','analysis/witness')):
            check(filehash(ROOT/k)==h,'frozen bridge changed')
    plan.import_project('p02')
    bridge=plan.MODS['bridge']
    check(Path(bridge.__file__).resolve()==ROOT/'roles/bridge_p02/bridge.py','wrong bridge')
    check(bridge.DOCKER[:2]==['docker','run'] and
          bridge.IMAGE=='sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7','unpinned capsule')
    for key in ('--pull','--network','--cap-drop','--security-opt','--pids-limit','--user','--cpus','--memory'):
        check(key in bridge.DOCKER,'isolation')
    check(not set(bridge.DOCKER).intersection(('--privileged','--mount','-v','--volume','--env','--env-file')) and
          '--read-only' in bridge.DOCKER and '--rm' in bridge.DOCKER,'unapproved Docker arguments')
    for arg,value in [('--network','none'),('--user','65534:65534'),('--pull','never'),('--cap-drop','ALL'),
                      ('--security-opt','no-new-privileges')]:
        check(bridge.DOCKER[bridge.DOCKER.index(arg)+1]==value,'wrong isolation flag')
    return bridge,witnesses('p02',plan.MODS['probes'])


def material(bridge,prior,card,record):
    early,old=bridge._card(prior['key'])
    check(early['judge']==prior['judge'] and digest(old['files'])==prior['visible'],'early key changed')
    spec=parse(bridge.read(early['judge']))
    check(spec['pre']==early['pre'] and spec['runtime']==bridge._catalog()['runtime'] and
          spec['docker']==bridge.DOCKER and spec['image']==bridge.IMAGE,'different engine')
    refs=parse(bridge.read(spec['oracle']))
    files={'judge.py':bridge.read(refs['code']),'case/spec.json':bridge.encode(refs['checks'])}
    n=len(refs['checks']['positive'])
    check(n>=2,'early tests incomplete')
    base=record['base_key'] if card['slot'] else card['key']
    _,state=bridge._card(base)
    check(digest(record)==card['entry'] and digest(state['files'])==card['visible'],'late state changed')
    return base,state,files,n


def test(bridge,state,scripts,count,edits):
    """Нет ни группы, ни идентификатора сессии, ни результатов текущей задачи."""
    timer=time.monotonic_ns()
    started=time.time_ns()//10**6
    bridge._validate(state,edits)
    package=bridge._pack(state,edits,scripts)
    try:
        measurements=bridge._run(package)
    except bridge.InfrastructureError as exc:
        measurements=[dict(status='infrastructure',detail=digest(str(exc)))]
    clean=[]
    for sample in measurements:
        output={'status':sample['status'],'body':digest(sample)}
        if 'checks' in sample:
            output.update(n=len(sample['checks']),ok=sample['checks'].count('ok'))
        clean.append(output)
    result=dict(target=digest(state['files']),test=digest({k:sha(v) for k,v in scripts.items()}),n=count,
             patch=digest({k:sha(v) for k,v in edits.items()}),capsule=sha(package),
             started_ms=started,elapsed_ms=(time.monotonic_ns()-timer)//10**6,
             trial=clean,state=classify(clean,count))
    return dict(**result,digest=digest(result))


def locked_evaluate(dest,bridge,state,scripts,n,files):
    if not dest.exists():
        r=test(bridge,state,scripts,n,files)
        with dest.open('xb') as f:f.write(data(r)+b'\n')
    r=load(dest)
    assess_repeat(r,digest(state['files']),digest({k:sha(v) for k,v in files.items()}))
    check(r['test']==digest({k:sha(v) for k,v in scripts.items()}) and n==r['n'],'altered late test')
    return r


def lists():
    records={coordinate(x):x for x in rows(ROOT/'private/locked-hist02/entries.jsonl')}
    cards={coordinate(x):x for x in rows(ROOT/'export/hist02/cards.jsonl')}
    check(len(cards)==len(records)==240,'source length')
    return records,cards


def baseline(bridge,generate,out,dry=False):
    records,cards=lists()
    result=[]
    experiment=expected_inputs(ROOT)
    start=out/'start.json'
    if not dry:
        if start.exists():check(load(start)['inputs']==experiment,'input mismatch')
        else:
            with start.open('xb') as f:f.write(data(dict(utc_ms=time.time_ns()//10**6,inputs=experiment))+b'\n')
    for pair,c in cards.items():
        if not c['ancestors']:continue
        from_t,=c['ancestors']
        prior=cards[from_t,0]
        base,state,scripts,n=material(bridge,prior,c,records[pair])
        if c['slot']:
            answers=dict(generate(c['key'],bridge._source(state)))
            check(set(answers)=={'reference','alternate'},'unequal controls')
        else:
            # Преобразованные байты именно опубликованного изменения в ограниченных файлах.
            _,post=bridge._card('after:'+base)
            replacements={name:bridge.read(post['files'][name]) for name in c['source_files']}
            reference_match(ROOT,c,{k:sha(v) for k,v in replacements.items()})
            answers={'reference':replacements}
        t,s=pair
        if dry:
            for v in answers.values():bridge._validate(state,v)
            result.append((t,s,n,sorted(answers)))
            continue
        receipts={label:locked_evaluate(out/f'{t:03}-{s}-{label}.json',bridge,state,scripts,n,edits)
                  for label,edits in {'parent':{},**answers}.items()}
        passed=all(v['state']=='passes' for v in receipts.values())
        result.append(dict(step=t,slot=s,key=c['key'],source=from_t,early_judge=prior['judge'],
                           old=bool(t-from_t>10),stratum=c['stratum'],eligible=passed,controls=receipts))
        if len(result)%12==0:print('input groups',len(result),flush=True)
    if dry:
        print('controls without tests',len(result),digest(result))
        return
    save_once(ROOT/'export/hist02/compatibility-gate.jsonl',result)
    measured=score_controls(ROOT)
    print('controls',measured['summary']['all'],len(measured['edges']),digest(measured))


def replay(bridge,out,threads):
    path=ROOT/'export/hist02'
    check((ROOT/'journal/hist02-closed.json').is_file() and
          load(path/'attestation.json')['prefix_sha256']==filehash(path/'primary.jsonl'),'not closed')
    check(load(ROOT/'journal/compatibility-complete.json')['frozen_files']['export/hist02/compatibility-gate.jsonl']
          ==filehash(path/'compatibility-gate.jsonl'),'controls not frozen')
    records,cards=lists()
    eligible={coordinate(c):c for c in rows(path/'compatibility-gate.jsonl') if c['eligible']}
    first=uniq(rows(path/'primary.jsonl'))
    appointments=rows(ROOT/'reg/hist02/plan.jsonl')
    ordered=sorted((p for p in appointments if p['id'] in first and coordinate(p) in eligible),
                   key=lambda r:digest(['compatibility',r['id']]))
    def job(row):
        pair=coordinate(row)
        link=eligible[pair]
        source=first[row['id']]
        folder=ROOT/source['source']
        check(folder.resolve()==ROOT/'raw/hist02/packets'/row['id'][:20] and
              filehash(folder/'changes.json')==source['artifacts']['changes.json'],'late participant identity')
        changes={name:text.encode('utf8') for name,text in load(folder/'changes.json').items()}
        receipt=None
        if source['judgment']['status']!='judged':
            result='no_submission'
        elif not changes:
            result='unchanged_pass'
        else:
            prior=cards[link['source'],0]
            _,state,scripts,n=material(bridge,prior,cards[pair],records[pair])
            receipt=locked_evaluate(out/(row['id']+'.json'),bridge,state,scripts,n,changes)
            result=receipt['state']
        return dict(id=row['id'],step=pair[0],slot=pair[1],old=link['old'],source=link['source'],
                    changes=digest({k:sha(v) for k,v in changes.items()}),outcome=result,receipt=receipt)
    result=[]
    with ThreadPoolExecutor(max_workers=threads) as pool:
        for i,v in enumerate(pool.map(job,ordered),1):
            result.append(v)
            if i%50==0:print('reviewed',i,flush=True)
    save_once(path/'compatibility.jsonl',result)


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('stage',choices=['check','controls','closed'])
    a.add_argument('--threads',type=int,choices=[1,2,3],default=1)
    args=a.parse_args()
    check(sys.flags.isolated and sys.flags.dont_write_bytecode and sys.flags.utf8_mode,'use -IB -X utf8')
    check(ROOT==Path.cwd() and (ROOT/'private/locked-hist02').is_dir(),'local lab')
    bridge,generate=kit()
    dest=ROOT/'work/compatibility'/args.stage
    if args.stage=='check':
        print('offline configuration',digest(expected_inputs(ROOT)))
        baseline(bridge,generate,dest,dry=True)
    else:
        check(load(ROOT/'journal/compatibility-start.json')['frozen_files']['analysis/check_previous.py']
              ==filehash(__file__),'new study version required')
        dest.mkdir(exist_ok=True,parents=True)
        if args.stage=='controls':baseline(bridge,generate,dest)
        else:replay(bridge,dest,args.threads)
