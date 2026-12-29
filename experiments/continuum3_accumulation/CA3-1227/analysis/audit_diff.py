"""Сопоставление с независимо закрытой ведомостью. Не импортирует код проверяющих."""
from collections import Counter
import math
from pathlib import Path
import sys
import argparse
from facts import check,data,digest,emit,filehash,load,read_run,rows,sha,uniq,parse
from stats import contrasts,overlay
from judges import write


def primary(root,run):
    if run=='fresh02':
        import freshset
        cfg,observations,remaining=freshset.read(root)
    else:
        cfg,observations,remaining=read_run(root,run)
    folder=root/'export'/run
    original=uniq(rows(folder/'primary.jsonl'))
    observed=overlay(observations,{})
    result=[]
    keys=('run','id','arm','step','slot','role','wave','session','receipt','status','started_ms','ended_ms',
          'calls','mem_calls','mem_ms','setup_ms','close_ms','profile_bytes')
    measures=('input_tokens','cached_input','output_tokens','shadow_deci_microusd')
    for r in observed:
        o=original[r['id']]
        result.append(dict(**{k:r[k]for k in keys},success=r['automatic'],
           **{k:o['metering'][k] for k in measures},before=o['logical_before'],after=o['logical_after'],
           physical_before=o['physical_before'],physical_after=o['physical_after'],patch_sha256=o['artifacts']['patch.diff']))
    if run=='fresh02':
        groups={a:[x for x in observed if x['arm']==a] for a in freshset.ARMS}
        projection={a:dict(n=len(v),success=sum(x['automatic'] for x in v)) for a,v in groups.items()}
        effects=freshset.report_contrasts(observed)
        comparisons={k:dict(n=x['n'],win=x['win'],loss=x['loss'],both=x['both'],neither=x['neither'],
                      delta_pp=x['paired_pp']) for k,x in effects.items() if x}
        return result,dict(rows=len(observed),probes=projection,pairs=comparisons)
    main=[x for x in observed if x['role']=='main']
    controls=[x for x in observed if x['role']=='probe']
    contrast=contrasts(main,controls)
    totals={arm:dict(n=sum(r['arm']==arm for r in main),success=sum(r['automatic']for r in main if r['arm']==arm))
            for arm in 'ABCD'}
    report=dict(rows=len(observed),main=totals,**{k:contrast[k]for k in ('H','M','G','Q','L')},E=None)
    return result,report


def primary_inputs(root,runs):
    output=[]
    summary={}
    for run in runs:
        observed,calc=primary(root,run)
        output.extend(observed)
        summary[run]=calc
    return output,parse(data(summary))


def own_lock(root,suite,runs):
    out,summary=primary_inputs(root,runs)
    folder=root/'export'/'control'/suite
    write(folder/'orchestrator.jsonl',emit(out))
    write(folder/'report.json',data(summary)+b'\n')
    print(suite,len(out),sha(emit(out)),digest(summary))


def same(x,y):
    if type(x)==float or type(y)==float:
        return (type(x) in (float,int) and type(y) in (float,int) and
                math.isfinite(x) and math.isfinite(y) and math.isclose(x,y,abs_tol=1e-8,rel_tol=1e-11))
    return type(x)==type(y) and x==y


def compare(expect,actual,at,errors):
    if isinstance(expect,dict) and isinstance(actual,dict):
        for k,v in expect.items():
            dest=at+[str(k)]
            if k not in actual:errors.append(dict(where=dest,kind='missing'))
            else:compare(v,actual[k],dest,errors)
    elif not same(expect,actual):
        errors.append(dict(where=at,kind='value',control_hash=digest(expect),recount_hash=digest(actual)))


def measurement(lock,independent,original_report,second_report):
    a=uniq(lock)
    b=uniq(independent)
    diffs=[]
    for rid in sorted(a.keys()|b.keys()):
        if rid not in a:
            diffs.append(dict(where=[rid],kind='unexpected id'))
        elif rid not in b:
            diffs.append(dict(where=[rid],kind='missing id'))
        else:compare(a[rid],b[rid],[rid],diffs)
    ag=[]
    compare(original_report,second_report,[],ag)
    return dict(controlled=len(a),reviewed=len(b),fields=sum(len(r) for r in lock),
          row_differences=diffs,summary_differences=ag,agreement=not diffs and not ag,
          raw_by_field=dict(Counter(v['where'][-1] for v in diffs)))


def recount(root,suite,auditor,mode):
    f=root/'export/control'/suite
    g=root/'roles'/auditor
    my_rows=rows(f/'orchestrator.jsonl')
    report=load(f/'report.json')
    expected,summary=primary_inputs(root,list(dict.fromkeys(row['run'] for row in my_rows)))
    check(my_rows==expected and report==summary,'orchestrator changed')
    raw=g/'rows.jsonl'
    detail=g/'report.json'
    result=measurement(my_rows,rows(raw),report,load(detail))
    result.update(control=filehash(f/'orchestrator.jsonl'),primary_report=filehash(f/'report.json'),
        independent=filehash(raw),recalculated=filehash(detail),reviewer=auditor,scope='automatic before expert layer')
    dest=f/'comparison.json'
    if mode=='join':write(dest,data(result)+b'\n')
    else:check(load(dest)==result,'recount changed')
    return result


if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('action',choices=['lock','join','verify'])
    a.add_argument('suite')
    a.add_argument('names',nargs='+')
    opt=a.parse_args()
    if opt.action=='lock':own_lock(Path.cwd(),opt.suite,opt.names)
    else:
        auditor,=opt.names
        result=recount(Path.cwd(),opt.suite,auditor,opt.action)
        print(opt.suite,result['controlled'],len(result['row_differences']),len(result['summary_differences']))
        if not result['agreement']:print(result['raw_by_field'])
