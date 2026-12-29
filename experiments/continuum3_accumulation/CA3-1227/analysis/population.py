"""Проверка допуска и фактического охвата. Матрица цели не создаёт мнимых исполнителей."""
from collections import Counter
from pathlib import Path
from facts import K, STRATA, check, digest, filehash, load, registered, rows, uniq

BARRIERS = {
    'p01': 'Нет подтверждённых в заданной выборке обращений Trac до изменения.',
    'p02': 'Один сбалансированный проект. Измерять отдельно; менее трёх независимых семейств.',
    'p03': 'Подтверждено 74 пригодных случая, требуется 200.',
    'p04': '32 исходных связки, смешанные уведомления об условиях использования.',
    'p05': '19 пересмотров при минимуме 20. Только диагностика; 40 уточнённых формулировок.',
    'r02': '11 пересмотров вместо 20; 17 замечаний к формулировке или проверке. Выдача не разрешена.',
    'r06': '66 пригодных случаев, неполный охват условий использования и зависимостей.',
}


def screen(root):
    folder=root/'roles/corpus'
    registries=[load(folder/name) for name in ('protocol.json','reserve.json')]
    register=load(folder/'initial-register.json')+load(folder/'additional-register.json')
    index=uniq(register,'project')
    check(len(index)==12 and sum(x['after_dedup'] for x in register)==2980, 'screening count')
    report=[]
    for k,item in enumerate(registries):
        for project,(repo,license_id,language,topic) in item['families'].items():
            stats=index[project]
            n=stats['after_dedup']
            reason=BARRIERS.get(project, f'После отбора {n} связок, требуется не менее 200.')
            eligibility={'p02':'individual_case','p05':'diagnostic','r02':'withheld'}.get(project,'rejected')
            check(n<200 or project in BARRIERS, 'unaccounted candidate')
            report.append(dict(project=project, repository='https://github.com/'+repo, license_hint=license_id,
                              language=language, area=topic, registration='supplement' if k else 'initial',
                              linked_after_dedup=n, draft=stats['draft_size'], reserve=stats['reserve'],
                              technical_disposition=eligibility, field=False, reason=reason))
    check(len(uniq(report,'project'))==len(index),'unreviewed candidate')
    check(sum(r['draft']+r['reserve'] for r in report)==2609 and
          sum(r['draft'] for r in report)==1000, 'candidate totals')
    check(load(root/'roles/field_p02/results.json')['verified_local']==258, 'p02 vetting')
    p03=load(root/'roles/field_p03/summary.json')
    check(p03['target']-p03['missing']==p03['qualifying_runs']//9==74, 'p03 vetting')
    check(load(root/'roles/field_p05/summary.json')['technical_compatible']==303, 'p05 vetting')
    check(load(root/'roles/field_r06/summary.json')['verified_local']==66, 'r06 vetting')
    return report


def coverage():
    blocks=[]
    for project in ('p01','p02','p03','p04','p05'):
        previous=0
        for k in K:
            for role,arms,values in [('main',list('ABCD'),range(previous+1,k+1)),
                                     ('probe',['A','B','C','D','D0','D10'],range(1,9)),
                                     ('rebuild',['D10'],range(k-9,k+1) if k!=10 else ())]:
                if not values:
                    continue
                blocks.append(dict(target=project,checkpoint=k,role=role,arms=arms,
                    coordinates='slot' if role=='probe' else 'step',first=values[0],last=values[-1],
                    goal=len(arms)*len(values),state='not_admitted',issued=0,
                    reason='Нет трёх пригодных независимых семейств; подтверждающее поле не открывалось. '+
                           BARRIERS[project]))
            previous=k
    totals={role:sum(b['goal'] for b in blocks if b['role']==role) for role in ('main','probe','rebuild')}
    check(totals=={'main':4000,'probe':1200,'rebuild':200},'field dimensions')
    return blocks


def card_chain(root,run):
    directory=root/'export'/run
    cards=rows(directory/'cards.jsonl')
    main=[r for r in cards if not r['slot']]
    probes=[r for r in cards if r['slot']]
    steps=rows(directory/'transitions.jsonl')
    check(len(main)==len(steps)==200 and len(probes)==40, 'missing step')
    project=main[0]['project']
    check(all(r['project']==project and r['run']==run for r in cards),'wrong card set')
    check(len({c['task'] for c in cards})==240, 'duplicate task')
    prev=None
    commits=set()
    for i,(job,edge) in enumerate(zip(main,steps,strict=True),1):
        check(i==job['step']==edge['step'] and job['pre_rev']==edge['pre'] and
              len(edge['intervening'])==job['gap'] and job['next_rev']==edge['target'], 'chronology')
        check(prev is None or prev==edge['pre'], 'skipped transition')
        seq=[edge['target']]+edge['intervening']
        check(not commits.intersection(seq) and len(seq)==len(set(seq)) and edge['after']==seq[-1],'transition')
        commits.update(seq)
        prev=edge['after']
        if run!='reserve02':
            check(job['issue_precedes_observed_git'] is True and job['requirement_existed_before_solution']
                  is None and job['admitted'], 'provenance level')
    for k in K:
        bundle=[j for j in probes if j['step']==k]
        check(Counter(j['stratum']for j in bundle)==dict.fromkeys(STRATA,2), 'probe composition')
        check(all(j['pre_rev']==steps[k-1]['after'] for j in bundle),'probe against wrong checkout')
    census=dict(project=project, main=len(main), probes=len(probes), transitions=len(commits),
                skipped=len(commits)-len(main), strata=Counter(c['stratum'] for c in main),
                clarified=sum(c['clarified'] is True for c in main),
                pr=Counter(str(c['pr_status']) for c in main), first=steps[0]['pre'], last=steps[-1]['after'])
    if run=='reserve02':
        check(census['strata']==load(root/'roles/chronology_r02/summary.json')['counts'],'reserve composition')
        return census
    protocol=load(root/'reg'/run/'protocol.json')
    gate=load(directory/'gate.json')
    check(filehash(directory/'gate.json')==protocol['local']['gate.json'] and
          gate['approved'] and not gate['formal'] and not gate['api'] and gate['run']==run,'admission mismatch')
    ev=gate['evidence']
    check(census['strata']==ev['composition'] and census['transitions']==ev['transitions'] and
          census['skipped']==ev['omitted'] and census['first']==ev['first'] and census['last']==ev['last'],
          'source chain mismatch')
    census.update(earliest_margin_s=ev['earliest_margin_s'],time_reversals=ev['time_reversals'])
    census['controls']=controls(root,project,main,probes)
    check(census['controls']==ev['replay'], 'control set mismatch')
    return census


def controls(root, project, main, probes):
    folder=root/'evidence'/f'witness-{project}-bridge1'
    summary=load(folder/'summary.json')
    scope=rows(folder/'scope.jsonl')
    records=[]
    for i,(job,bounds) in enumerate(zip(main,scope,strict=True),1):
        check(job['key']==bounds['id'] and bounds['scope_ok'] and bounds['lines']<=220
              and bounds['files']<=5 and i==bounds['step'], 'invalid scope')
        for label in ('parent','reference','wrong'):
            src=load(folder/f'{i:03}-{label}.json')
            trial=src['trial']
            check(trial['step']==i and trial['id']==job['key'] and trial['judge']==job['judge'] and
                  trial['variant']==label and src['ok'] and src['assessment']['success']==int(label=='reference'),
                  'field witness mismatch')
            records.append(trial)
    check(summary['trials']==digest(records) and len(records)==summary['attempts']==summary['expected']==600,
          'witness receipts')
    folder=root/'evidence'/f'probe-scope-{project}-one'
    details=rows(folder/'scope.jsonl')
    summary=load(folder/'summary.json')
    successful=0
    smoke=0
    maxlines=0
    for card,checkup in zip(probes,details,strict=True):
        check(card['key']==checkup['key'] and (card['step'],card['slot'])==(checkup['step'],checkup['slot'])
              and {v['label'] for v in checkup['scope']}==
              {'reference','alternate' if project=='p02' else 'alternative'}, 'probe assignment')
        for method in checkup['scope']:
            check(method['scope_ok'] and method['files']<=5 and method['lines']<=220, 'unreachable probe')
            successful+=1
            maxlines=max(maxlines, method['lines'])
        smoke+=int(bool(checkup.get('smoke')))
    check(successful==summary['passed']==80 and smoke==summary['smoke']==5, 'probe coverage')
    return dict(max_changes=max(r['lines'] for r in scope),max_files=max(r['files'] for r in scope),
                max_probe_changes=maxlines,passed=len(records),tested=len(records),probe_controls=successful,
                probe_smoke=smoke, project=project)


def standard(root,run,reason):
    """Реестр статусов содержит и неизданные плановые строки, без мнимых часов и идентификаторов сессий."""
    if run=='fresh02':
        import freshset
        config,plan,_=freshset.registration(root)
    else:
        config,plan,_=registered(root,run)
    folder=root/'export'/run
    if (folder/'attestation.json').exists():
        pending=uniq(rows(folder/'pending.jsonl'))
        closed=uniq(rows(folder/'sealed.jsonl'))
    else:
        check(run in ('hist05','fresh02') and len(list((root/'journal').glob('hist05-[0-9][0-9][0-9].json')))==1,
              'missing closed material')
        pending={p['id']:dict(id=p['id'],state='planned') for p in plan}
        closed={}
    check(set(pending).isdisjoint(closed) and set(pending)|set(closed)==set(uniq(plan)), 'partial matrix')
    out=[]
    for p in plan:
        rid=p['id']
        status=dict(run=run,stage=config['stage'],**{k:p[k] for k in ('project','id','wave','step','slot','role','arm')})
        if rid in closed:
            row=closed[rid]
            status.update(state='sealed',status=row['status'],receipt=row['receipt'],reason=None)
        else:
            check(reason, 'missing pause reason')
            status.update(state=pending[rid]['state'],status=None,receipt=None,reason=reason)
        out.append(status)
    return out


if __name__=='__main__':
    root=Path.cwd()
    print('candidates',len(screen(root)),'target matrix',sum(b['goal'] for b in coverage()))
    for run in ('hist02','hist05','reserve02'):
        print(run,card_chain(root,run))
