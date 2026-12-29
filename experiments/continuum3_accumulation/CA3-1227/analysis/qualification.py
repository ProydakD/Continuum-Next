"""Контроль перед историческим случаем. Не открывает судейские ответы и доли успехов."""
from pathlib import Path
from statistics import median
import datetime as dt
import sys
sys.path.insert(0,str(Path('lab').resolve()))
from common import load,rows,filehash,sha,digest,check,save,durable,emit,ms,inventory,nbytes,physical,EMPTY
from facts import REQUEST,K,registered,short_usage,equiv


def qualification():
    root=Path('raw/dev1')
    d,registration,cards=registered(Path.cwd(),'dev1')
    plan=[x for x in registration if x['wave']<=18]
    check(len(plan)==88,'insufficient opening')
    sealed=(root/'sealed.jsonl').read_bytes().splitlines()[:len(plan)]
    check([__import__('json').loads(x)['id'] for x in sealed]==[p['id'] for p in plan],'incomplete open block')
    proof=[]
    sessions=set()
    snapshots={}
    mounted={}
    for p in plan:
        rid=p['id']
        folder=root/'packets'/rid[:20]
        r=load(folder/'response.json')
        issue=rows(folder/'trace.jsonl')[0]['body']
        request=load(folder/'request.json')
        check(all(issue[k]==p[k] for k in ('task','snapshot','judge')) and
              issue['session']==r['session'] and issue['assignment']==rid==r['assignment'],'issue')
        check(all(filehash(folder/k)==v for k,v in r['artifacts'].items()),'receipt mutation')
        th=r['thread_settings']
        check(th['session'] not in sessions and th['isolated'] is th['ephemeral'] is True and not th['parent']
              and not th['inherited_files'] and not th['initial_turns'] and th['model']==REQUEST['model']
              and th['effort']==REQUEST['reasoning_effort'] and request['config']==REQUEST,'unverified settings')
        sessions.add(th['session'])
        paths=issue['visible']
        check(mounted.setdefault(p['wave'],paths)==paths,'workspace equality')
        current=snapshots.get(p['parent'],sha(EMPTY))
        check(r['physical_parent_confirmed']==current,'profile not correctly initialized')
        if p['slot'] or p['arm']=='A':
            check(r['artifacts']['physical.manifest']==current and not (root/'profiles'/rid[:20]).exists(),
                  'unexpected persistent profile')
        else:
            snapshots[rid]=sha(physical(root/'profiles'/rid[:20]))
            check(snapshots[rid]==r['artifacts']['physical.manifest'],'profile changed')
        final=r['final']
        check(final['status'] in ('completed','timeout'),'infra')
        u=short_usage(final.get('usage') or final.get('usage_lower_bound') or {})
        proof.append(dict(id=rid,arm=p['arm'],role=p['role'],wave=p['wave'],started=issue['started_ms'],
              ended=r['timing']['end'],response=filehash(folder/'response.json'),before=current,
              seconds=(r['timing']['end']-issue['started_ms'])/1000,bounded=int(final['status']=='timeout'),
              meter_complete=bool(final.get('usage')),shadow_observed=equiv(u),usage=u))
    parent={e['arm']:e['id'] for e in plan if e['step']==10 and not e['slot']}
    check(all(p['parent']==parent['D'] if p['arm'] in ('D','D10') else
              p['parent']==None if p['arm'] in ('D0','A') else p['parent']==parent[p['arm']]
              for p in plan if p['slot']),'probe provenance')
    times=[]
    for w in range(1,19):
        block=[r for r in proof if r['wave']==w]
        start,end=min(r['started'] for r in block),max(r['ended'] for r in block)
        check(not times or start>=times[-1]['end'],'cross-barrier overlap')
        times.append(dict(start=start,end=end,span_s=(end-start)/1000))
    groups={}
    estimate=0
    for role,armset in [('main','ABCD'),('probe',('A','B','C','D','D10','D0'))]:
        for a in armset:
            x=[e for e in proof if e['arm']==a and e['role']==role]
            charge=[e['shadow_observed'] for e in x]
            check(None not in charge,'missing usage')
            mean=sum(charge)/len(x)/1e7
            groups[role+'-'+a]=dict(n=len(x),median_s=median(e['seconds'] for e in x),
                                    mean_observed_shadow=mean,censored=sum(e['bounded'] for e in x))
            estimate+=mean*(40 if role=='probe' else 240 if a=='D' else 200)
    pilot_span=(times[-1]['end']-times[0]['start'])/1000
    check(load('evidence/controls.json')['technical_only'] is True,'controls absent')
    result=dict(purpose='resource and identity check only, no outcomes',sessions=len(sessions),
           waves=len(times),first_point=10,main=40,probe=48,saved_profiles=len(snapshots),
           development_span_s=pilot_span,equivalent_hours_per_240_waves=pilot_span/18*240/3600,
           one_project_shadow_at_observed_rates=estimate,all_five_shadow_at_observed_rates=5*estimate,
           assumption='D10 rebuild at D-main rate. Unfinished usage right censored. Forecast, not a bill or bound.',
           groups=groups,anchor=filehash('journal/dev1-018.json'),prefix=sha(b'\n'.join(sealed)+b'\n'),
           raw=digest(proof),controls=filehash('evidence/controls.json'),times=times)
    path=Path('evidence/open-qualified.json')
    if path.exists():check(load(path)==result,'qualification drift')
    else:save(path,result)
    print({k:v for k,v in result.items() if k not in ('groups','times','raw')})
    print('censored',sum(g['censored']for g in groups.values()),'saved',filehash(path))


if __name__=='__main__':qualification()
