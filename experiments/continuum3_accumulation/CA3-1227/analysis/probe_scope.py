"""Допуск: обе авторские реализации доступны в лимитах участника. Ни одного запроса к модели."""
import argparse
from collections import Counter
import itertools
from pathlib import Path
import tempfile
import sys
import time
from types import SimpleNamespace
import witness
import actions
import plan
import dispatch
from common import load,rows,filehash,sha,digest,check,save,durable,emit,ms,inventory


def witnesses(project,probes):
    if project=='p02':
        def generate(key,files):
            card=probes._lookup(key)
            spec=probes.fetch(probes.PRIVATE/'authored',card['authored'])
            for label in ('reference','alternate'):
                code=spec['solutions'][label].encode()
                yield label,{probes.TARGET:files[probes.TARGET]+code}
        return generate
    if project=='p05':
        import bind
        tasks=bind.catalog.load()
        def generate(key,files):
            spec=probes.index()[key]
            for label in ('reference','alternative'):
                patch=bind.variants.edits(tasks[key],files,label)
                check(bind.visible_hash(patch)==spec['witnesses'][label],'unbound reference')
                yield label,patch
        return generate
    raise KeyError(project)


def exercise(root,project,entry,measure,variants):
    meta,vis,report=plan.metadata(entry)
    coord=entry['step'],entry['slot']
    check(all(meta[k]==measure[k] for k in ('judge','snapshot','task','card_hash')),'changed content')
    plan.KEYMAP[coord]=entry,meta
    generated=[]
    signals={}
    if entry['slot']==1:
        prior=inventory(root/'checkout')
        before=(root/'checkout').stat()
        _,spec,_=dispatch.prepare(root,'historical',[measure])
        check((root/'checkout').stat().st_ino==before.st_ino,'checkout replaced')
        prompt,hints,code,allowed,public=spec
        work=actions.Copy(code,allowed,SimpleNamespace(tools=[]),public)
        action=work.dispatch('run_checks',{})
        check(action['ok'] is True,'public smoke failed')
        signals=dict(prior=digest(prior),smoke=digest(action))
    check(inventory(root/'checkout')==meta['visible'],'probe checkpoint changed')
    check(digest(meta['visible'])==measure['visible'],'wrong checkout')
    for label,patch in variants(entry['key'],vis):
        proof=witness.example(plan.MODS['probes'],dict(key=entry['key'],base_prompt=meta['task']),patch,report)
        generated.append(dict(label=label,**proof))
    return dict(step=coord[0],slot=coord[1],key=entry['key'],scope=generated,**signals)


def main(project,revision):
    out=Path('evidence')/('probe-scope-'+project+'-'+revision)
    src=Path('private/preflight')/project/'all1'
    measurements={m['key']:m for m in rows(src/'measurements.jsonl') if m['slot']}
    entries=[r for r in rows(src/'entries.jsonl') if r['slot']]
    check(len(measurements)==len(entries)==40,'incomplete checkpoints')
    plan.import_project(project)
    variants=witnesses(project,plan.MODS['probes'])
    inputs=dict(project=project,inputs=inventory(src),engine=inventory('field'),
                script=filehash(__file__),witness=filehash('analysis/witness.py'))
    save(out/'start.json',dict(inputs=inputs,time_ms=ms()))
    receipts=[]
    with tempfile.TemporaryDirectory(dir='work',prefix='dry-checkpoint') as path:
        root=Path(path).resolve()
        (root/'checkout').mkdir()
        for e in entries:
            receipt=exercise(root,project,e,measurements[e['key']],variants)
            receipts.append(receipt)
            if e['slot']==8: print(project,'S'+str(e['step']),len(receipts),'cases',flush=True)
    durable(out/'scope.jsonl',emit(receipts))
    checks=[e for receipt in receipts for e in receipt['scope']]
    bad=[i for i in checks if not i['scope_ok']]
    status=dict(project=project,probes=len(receipts),attempts=len(checks),passed=len(checks)-len(bad),
                smoke=sum('smoke' in r for r in receipts),max_files=max(e['files'] for e in checks),
                max_lines=max(e['lines'] for e in checks),end_ms=ms(),source=sha(emit(receipts)))
    save(out/'summary.json',status)
    print(status)
    check(not bad,'invalid witness')


if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('project',choices=['p02','p05'])
    a.add_argument('rev',choices=['one','two','three','four'])
    opt=a.parse_args()
    main(opt.project,opt.rev)
