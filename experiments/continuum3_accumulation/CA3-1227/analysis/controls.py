"""Различимость зарегистрированной процедуры. Синтетические проверки, не результаты работы агентов."""
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path('kit/scripts').resolve()))
import simulate,analyze,uncertainty
sys.path.insert(0,str(Path('lab').resolve()))
from common import load,rows,filehash,sha,digest,check,save,durable,emit,ms,inventory


def synthetic(mode,targets):
    design,cases,plan,obs=simulate.generate(5,mode)
    report=analyze.analyze(design,plan,obs)
    ci=uncertainty.bootstrap(report,seed=274200,draws=10000)
    def contrast(k,arm):return report['aggregate'][k]['probe'][arm]['delta_pp']['mean']
    recovered=dict(H10=contrast(10,'D10'),H50=contrast(50,'D10'),H200=contrast(200,'D10'),
                   M200=contrast(200,'D0'),G=report['history_growth_200_minus_50_pp']['mean'],
                   Q=report['aggregate'][200]['prefix']['B']['delta_pp']['mean'])
    check(recovered==dict(zip(('H10','H50','H200','M200','G','Q'),targets,strict=True)),
          'incorrect recovery of synthetic contrast')
    check(report['stage']==ci['stage']=='synthetic' and len(plan)==5400 and ci['projects']==5,
          'synthetic data mislabelled')
    return dict(test_only=mode,assignments=len(plan),observed=recovered,bootstrap=ci,inputs=sha(emit(obs)),
                plan_sha256=sha(emit(plan)))


def main():
    controls={'equal':[0,0,0,0,0,0],'recent':[0,0,0,25,0,0],'growth':[0,12.5,37.5,37.5,25,12.5]}
    results=[]
    for mode,expected in controls.items():
        results.append(synthetic(mode,expected))
        print('SYNTHETIC',mode,results[-1]['observed'],flush=True)
    source=Path('roles/continuum/probe.report.json')
    actual=load(source)
    lifecycle=actual['changed_source']
    check([lifecycle[x] for x in ('without_watch','after_explicit_verification','after_withdrawal')]==
          ['use','recheck','exclude'] and actual['snapshot_preserved'] and actual['result']=='PASS',
          'withdrawal check')
    saved=dict(technical_only=True,contrasts=results,withdrawal_mcp=dict(source=filehash(source),actions=lifecycle))
    dest=Path('evidence/controls.json')
    if dest.exists():check(load(dest)==saved,'control drift')
    else:save(dest,saved)
    print(filehash(dest))


if __name__=='__main__':main()
