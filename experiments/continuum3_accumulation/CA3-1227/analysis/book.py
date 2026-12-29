"""Детерминированная сборка фактических показателей из переносимых записей. Нет исполнения заданий."""
from collections import Counter
import datetime as dt
import agencies
import checkpoints
import basis
import metadata_trace
import cutoffs
import recovery
import administrative
import retention
import compatibility
import paired_preservation
import finish_diagnostics
import task_costs
import factorial
import anchors
import anchor_subset
import limits
import dev_disputes
import audit_diff
import detail
import operations_log
import offline_repeat
import figures
import examples
import judges
import panels as partitioned
import eslpanels
import population
import reserve
import lookup
import notebook
import supplement
import probe_quality
import freshset
import stats
from facts import MONEY_SCALE, check, data, digest, emit, filehash, load, rows, uniq

TEMPLATE = 'kit/templates/result.template.json'
RECOMMENDATION = 'inconclusive'
FORMAL = 'blocked'
LAB_ID = 'CA3-1227'


def packet(files, path, value):
    check(path not in files,'duplicate output')
    if path.endswith('.jsonl'):
        content=emit(value)
    elif path.endswith('.json'):
        content=data(value)+b'\n'
    elif path.endswith('.md'):
        content=(value.rstrip()+'\n').encode()
    else:
        check(isinstance(value,bytes),'binary output')
        content=value
    files[path]=content


def control_set(root, suite, auditor, runs):
    directory=root/'export/review'/suite
    reviewed=judges.verify(directory)
    source=load(directory/'source.json')
    check(sorted(runs)==source['runs'],'panel scope')
    ids={r['id'] for run in runs for r in rows(root/'export'/run/'primary.jsonl')}
    check(set(reviewed)==ids,'unreviewed appointment')
    trace=load(root/'journal'/('disputes-'+suite+'.json'))
    check(filehash(directory/'disputes.jsonl')==trace['show'] and trace['overlap']==len(ids)
          and trace['assessments']==source['original_hashes'][:2],'review changed')
    check(filehash(root/'reg/judging.md')==trace['rubric'],'rubric changed')
    assignments=source['roles']+([source['third']] if source['third'] else [])
    blind=uniq(rows(directory/'index.jsonl'))
    if suite=='freshpanel':
        check(all('context' in row for row in blind.values()),'no fresh source index')
        for component in ('one','two','third'):
            for rec in rows(directory/(component+'.jsonl')):
                check(set(rec['prior_ids'])<=set(blind[rec['id']]['context']),'not a referenced prior task')
    else:
        check(all('context' not in row for row in blind.values()),'external reference outside freshpanel')
    for role,original,name in zip(assignments,source['original_hashes'],('one','two','third')):
        raw=root/'roles'/role/'verdicts.jsonl'
        check(filehash(raw)==original and [judges.validate_one(v,blind) for v in rows(raw)]==
              rows(directory/(name+'.jsonl')), 'blind opinion mismatch')
    check(len(assignments)==len(source['original_hashes']), 'judge count')
    report=load(directory/'summary.json')
    check(not report['differing_cells'] or report['third']==report['differing_assignments'],
          'missing adjudicator')
    if suite=='eslpanel':
        import receipt233
        with receipt233.accounting(root):
            comparison=audit_diff.recount(root,suite,auditor,'verify')
    else:
        comparison=audit_diff.recount(root,suite,auditor,'verify')
    check(comparison['controlled']==len(ids),'incomplete independent count')
    pieces=(eslpanels if suite=='eslpanel' else partitioned).verify(root,suite)
    return reviewed,dict(suite=suite,roles=assignments,auditor=auditor,review=report,automatic=comparison,pieces=pieces)


def costs(root, reports, measured):
    installments=load(root/'evidence/install-rehearsal.json')
    check(installments['base']==load(root/'reg/versions.json')['base'] and
          installments['verified']['identical_product_sources']==50,'unverified installation')
    machine=load(root/'reg/rates.json')['sensitivity']
    check(machine['compute_hour']==0.3 and machine['human_hour']==30, 'tariff mismatch')
    totals=stats.totals(measured,True)
    terminal=Counter()
    for task in measured:
        terminal[task['status']]+=1
    technicians={name:next(e.get('payload',e.get('body'))['usage'] for e in
                 rows(root/'evidence/transport'/(name+'.jsonl')) if e.get('event',e.get('type'))=='complete')
                 for name in ('transport01','wire1')}
    charge_lower=sum(x['recorded']['shadow'] for x in measured if x['recorded']['shadow'] is not None)
    all_calls=[(x['started_ms'],x['ended_ms']) for x in measured]
    active=0
    tip=0
    for start,end in sorted(all_calls):
        active+=max(0,end-max(start,tip))
        tip=max(end,tip)
    return dict(operational_scope='main within each sequence only; calibration, probes, rebuilds and research separate',
                bill_api_usd=0,limit_api_usd=10,actual_full_cost=None,role_usage=None,preparation_actual=None,
                shadow_known_lower_bound_usd=charge_lower/MONEY_SCALE,
                per_run={r:v['roles'] for r,v in reports.items()},status=terminal,
                terminal_sessions=totals,any_active_wall_ms=active,
                technical_sessions_separate=technicians,reinstallation_ms=installments['prepared_ms'],
                reinstall_compute_illustration_usd={k:t/3_600_000*machine['compute_hour'] for k,t in
                                                  installments['prepared_ms'].items()})


def summary_row(assignment, sealed, vote):
    # Не подменяем исходный автоматический receipt. Составная квитанция включает оба слоя.
    layer={'sealed_receipt':sealed['receipt'],'vote_sha256':digest(vote) if vote else None,
           'accepted':assignment['accepted'],'automatic':assignment['automatic'],
           'strict':assignment['strict'],'supplement':assignment['supplement']}
    primary=dict(sealed)
    primary.update(success=assignment['accepted'],critical=int(assignment['human']['critical']==1),
                   receipt=digest(layer),repeat_errors=assignment['human']['repeat_errors'],
                   stale=assignment['human']['stale'],reinvestigations=assignment['human']['reinvestigations'],
                   missing_reason='Subscription, operator and mandatory costs unknown; model settings are not '
                         'backend attestation; critical=1 only if established; see annotations, unknowns retained.')
    return primary,dict(id=assignment['id'],run=assignment['run'],receipt=primary['receipt'],**layer)


def verify_supplement(root, observed):
    folder=root/'export/dev1'
    initial=load(root/'roles/red_team_design/s1.freeze.json')
    marked=rows(folder/'s1.jsonl')
    index=uniq(rows(folder/'primary.jsonl'))
    locked=dt.datetime.fromisoformat(load(root/'journal/dev1-s1.json')['utc']).timestamp()*1000
    expected={o['id'] for o in observed if f"{o['step']:03}-{o['slot']}" in initial['inputs']}
    check(expected==set(uniq(marked)), 'incomplete supplement')
    for s in marked:
        obj=load(folder/'s1'/(s['alias']+'.json'))
        report=obj['report']
        check(s['proof']==digest(obj) and s['alias']==obj['alias'] and s['value']==report['s1'] and
              s['prospective'] and report['case']==s['case'] and
              report['script_sha256']==initial['inputs'][s['case']]['s1_extra_sha256'] and
              report['sha256']==index[s['id']]['artifacts']['streams.py'] and
              index[s['id']]['started_ms']>locked, 'wrong supplemental receipt')


def effect_bounds(report):
    """Без предсказаний на невыданные строки: предельные интервалы дополнения матрицы одной семьи."""
    if report['mode']!='historical':return None
    def limits(pair,n):
        if not pair:return [-100.,100.]
        missing=n-pair['n']
        check(missing>=0,'too many pairs')
        y=pair['win']-pair['loss']
        unresolved=pair['unresolved']
        return [100*(y-unresolved['y']-missing)/n,100*(y+unresolved['x']+missing)/n]
    def dif(left,right):return [left[0]-right[1],left[1]-right[0]]
    bounds={}
    for k,node in report['intervals'].items():
        block=node['controls'] or report['probe_fragments'].get(k)
        for label,pair in [('H','D-D10'),('M','D-D0')]:
            bounds[label+str(k)]=limits(block['paired'][pair] if block else None,8)
    bounds['G']=dif(bounds['H200'],bounds['H50'])
    current=report['latest']
    bounds['Q']=limits(current['paired']['D-B'] if current else None,200)
    return bounds


def build(root,recipe):
    rehearsal=recipe['kind']=='rehearsal'
    runs=recipe['measured']
    check(recipe['lab']==LAB_ID and recipe['kind'] in ('rehearsal','candidate','delivery')
          and runs[:2]==['cal1','ref1'] and len(set(runs))==len(runs),'recipe')
    check(rehearsal or runs[:4]==['cal1','ref1','dev1','hist02'],'missing mandatory series')
    check(set(runs)<={'cal1','ref1','dev1','hist02','hist05','fresh02'},'unknown series')
    check('fresh02' not in runs or runs[-1]=='fresh02' and 'hist02' in runs,'parent must precede controls')
    files={}
    put=lambda name,value:packet(files,name,value)
    agents=agencies.build(root,runs)
    put('agents.jsonl',agents)
    enrolled=population.screen(root)
    screen2=reserve.screen(root)
    put('evidence/second-screen.json',screen2)
    field=population.coverage()
    cohort={name:population.card_chain(root,name) for name in ('hist02','hist05','reserve02')}
    put('evidence/selection.json',dict(projects=enrolled,histories=cohort))
    put('field-target.jsonl',field)
    for tag in retention.HISTORIES:
        put('measurements/'+tag+'/retention.json',retention.design(root,tag))
    if (root/'export/hist02/compatibility-gate.jsonl').is_file():
        put('measurements/hist02/compatibility-gate.json',compatibility.score_controls(root))
    elif not rehearsal:check(False,'qualification for supplemental checks required')
    if (root/'export/hist02/behavior-checks.jsonl').is_file():
        transfer=anchors.score(root)
        put('measurements/hist02/behavior.json',transfer)
        put('measurements/hist02/behavior-by-age.json',anchor_subset.matrix(transfer))
    elif not rehearsal:check(False,'missing prior contrast validation')
    if (root/'export/factorial/series1/run.json').is_file():
        put('measurements/factorial.json',factorial.summarize(root))
        put('measurements/factorial-smoke.json',factorial.summarize(root,'smoke2'))
    elif not rehearsal:check(False,'missing basis control')
    statuses=[]
    extra=['fresh02'] if (root/'journal/freeze-fresh02.json').exists() else []
    for run in dict.fromkeys(runs+([] if rehearsal else ['hist05']+extra)):
        statuses.extend(population.standard(root,run,recipe['omitted'].get(run)))
    uniq(statuses)
    put('assignments.jsonl',statuses)
    votes={}
    panels={}
    for panel in recipe['panels']:
        suite=panel['suite']
        current,metrics=control_set(root,suite,panel['auditor'],panel['runs'])
        check(not (set(votes)&set(current)) and suite not in panels,'overlap in panels')
        votes.update(current)
        panels[suite]=metrics
    put('evidence/crosschecks.json',panels)
    reports={}
    repeats={}
    observed=[]
    adjudicated=[]
    links=[]
    patchlog=[]
    resume=[]
    used=set()
    fresh=None
    for run in runs:
        if run=='fresh02':
            check(reports['hist02']['complete'],'terminal control requires closed SQLFluff')
            fresh,records=freshset.analyze(root,used,votes,reports['hist02']['effects'])
        elif run=='hist05':
            import receipt233,last_gap
            put('measurements/hist05/recovery233.json',receipt233.report(root))
            put('measurements/hist05/last-gap.json',last_gap.report(root))
            with receipt233.accounting(root):
                result,records=stats.assess(root,run,votes,used)
        else:
            result,records=stats.assess(root,run,votes,used)
        repeats[run]=offline_repeat.report(root,run)
        if run in ('hist02','hist05','fresh02'):
            import verdict_receipts
            put(f'measurements/{run}/receipt-links.json',verdict_receipts.report(root,run))
        folder=root/'export'/run
        old=uniq(rows(folder/'sealed.jsonl'))
        for row in records:
            rid=row['id']
            assignment,link=summary_row(row,old[rid],votes.get(rid))
            adjudicated.append(assignment)
            links.append(link)
        if run=='dev1':
            verify_supplement(root,records)
            put('measurements/dev1/finish-diagnostics.json',finish_diagnostics.report(root))
            if (folder/'disputed-behavior.jsonl').is_file():
                put('measurements/dev1/disputed-behavior.json',dev_disputes.report(root))
            elif not rehearsal:check(False,'behavior control not finished')
        if run=='hist02':
            put('measurements/hist02/recovery104.json',recovery.report(root))
            put('measurements/hist02/recovery165.json',recovery.report_165(root))
            import owner_window,time_membership
            previous,window=owner_window.measured(root,records)
            put('measurements/hist02/schedule-cut.json',previous)
            put('measurements/hist02/owner-window.json',window)
            put('measurements/hist02/cut-membership.json',
                time_membership.assess(root,(folder/'sealed.jsonl').read_bytes()))
            baseline=paired_preservation.measure(root,records)
            put('measurements/hist02/previous-tests.json',baseline)
            if (folder/'repeat-followup.jsonl').is_file():
                import repeat_study
                put('measurements/hist02/repeat-followup.json',repeat_study.report(root))
            elif not rehearsal:check(False,'resolution of repeat difference missing')
            if (root/'journal/public-cases-applied-done.json').is_file():
                import public_scoring
                put('measurements/hist02/public-followup.json',public_scoring.report(root))
            elif not rehearsal:check(False,'missing public issue analysis')
            if (root/'journal/boundary-done.json').is_file():
                import boundary_grid
                put('measurements/hist02/boundary-grid.json',boundary_grid.report(root))
            elif not rehearsal:check(False,'missing grid evidence')
            if (root/'journal/dialect-done.json').is_file():
                import dialect_scope
                wide,claims=dialect_scope.report(root)
                put('measurements/hist02/dialect-scope.json',wide)
                put('measurements/hist02/dialect-detail.jsonl',claims)
                if (root/'journal/dialect-first-done.json').is_file():
                    import dialect_first
                    put('measurements/hist02/dialect-first.json',dialect_first.report(root,claims))
                elif not rehearsal:check(False,'missing isolated dialect follow-up')
            elif not rehearsal:check(False,'missing compatibility evidence')
            if (folder/'per-check.jsonl').is_file():
                import first_failures
                put('measurements/hist02/per-check.json',first_failures.analyze(root))
            put('measurements/hist02/previous-controlled.json',anchor_subset.subset(transfer,baseline))
        report_dir='measurements/'+run+'/'
        if run in ('hist02','hist05'):
            import clues,transmission
            letter=clues.SERIES[run][-1]
            if (root/'journal'/('clue-'+letter+'-done.json')).is_file():
                put(report_dir+'clues.json',clues.report(root,run))
            elif not rehearsal:check(False,'missing condition review')
            role='cause_sql' if run=='hist02' else 'cause_esl'
            if (root/'journal'/(role.replace('_','-')+'-done.json')).is_file():
                put(report_dir+'transmission.json',transmission.report(root,role))
            elif not rehearsal:check(False,'missing independent transmission review')
        if run=='hist05':
            import diagnostic_cut
            put(report_dir+'diagnostic-cut.json',diagnostic_cut.report(root,records))
            if (root/'journal/js-suites-done.json').is_file():
                import esl_recheck
                put(report_dir+'suites.json',esl_recheck.report(root))
            elif not rehearsal:check(False,'missing RuleTester histories')
            if (root/'journal/js-public-done.json').is_file():
                import js_public
                put(report_dir+'js-public.json',js_public.report(root))
            elif not rehearsal:check(False,'missing ESLint public issue checks')
            if (root/'journal/js-boundaries-done.json').is_file():
                import esl_boundaries
                put(report_dir+'js-boundaries.json',esl_boundaries.report(root))
            elif not rehearsal:check(False,'missing ESLint contract follow-up')
        if run in lookup.LEVEL:
            put(report_dir+'notebook.json',notebook.report(root,run))
        if run in lookup.LEVEL and result['complete']:
            covered,samples=lookup.read(root,run)
            put(report_dir+'lookup.json',covered)
            put(report_dir+'lookup-detail.jsonl',samples)
        schedule=checkpoints.waves(root,run,records)
        put(report_dir+'waves.jsonl',schedule)
        resume.append(checkpoints.resume_point(run,schedule))
        patches,similarity=detail.compare_first(root,run,records)
        patchlog.extend(patches)
        results_by_task,chains=detail.lineage_summary(root,run,records)
        if run=='fresh02':
            fresh['total_incl_research']=stats.totals(records,True)
            put(report_dir+'terminal.json',fresh)
            put(report_dir+'measures.jsonl',records)
            put(report_dir+'lineage.json',results_by_task)
            put(report_dir+'older-than-ten.jsonl',chains)
            put(report_dir+'similarity.json',similarity)
            put(report_dir+'operations.json',detail.breakdown(root,run,records))
            observed.extend(records)
            continue
        evidence=examples.differences(result,records,uniq(chains))
        put(report_dir+'examples.json',evidence)
        put(report_dir+'measures.jsonl',records)
        put(report_dir+'lineage.json',results_by_task)
        put(report_dir+'older-than-ten.jsonl',chains)
        if run in ('hist02','hist05'):
            import chain_summary
            put(report_dir+'compound-evidence.json',chain_summary.summarize(chains))
        put(report_dir+'operations.json',detail.breakdown(root,run,records))
        price_ranges=limits.measure(root,records)
        put(report_dir+'limits.json',price_ranges)
        if run not in ('cal1','ref1'):
            put(report_dir+'matched.svg',figures.matched(result['project'],price_ranges))
        put(report_dir+'memory.json',operations_log.summarize(root,run,records))
        put(report_dir+'finish-policy.json',task_costs.summarize(root,run))
        delivery,positions=metadata_trace.report(root,run)
        put(report_dir+'metadata.json',delivery)
        put(report_dir+'metadata-positions.jsonl',positions)
        if run not in ('cal1','ref1'):
            put(report_dir+'earlier-bases.json',basis.measure(root,run,records))
        put(report_dir+'similarity.json',similarity)
        if run in ('hist02','hist05'):
            secondary,extra_cases=supplement.analyze(root,run,records)
            put(report_dir+'secondary.json',secondary)
            put(report_dir+'secondary-detail.jsonl',extra_cases)
            probe_summary,probe_entries=probe_quality.analyze(root,run,records)
            put(report_dir+'probe-quality.json',probe_summary)
            put(report_dir+'probe-quality-detail.jsonl',probe_entries)
            cut,events=cutoffs.measure(root,run,records)
            put(report_dir+'cutoffs.json',cut)
            put(report_dir+'cutoff-events.jsonl',events)
        thresholds=detail.route(result['economy']['trajectory'])
        put(report_dir+'thresholds.json',thresholds)
        if run not in ('cal1','ref1'):
            import ordinal
            dominance=ordinal.report(records,thresholds)
            put(report_dir+'resource-order.json',dominance)
            put(report_dir+'resource-order.svg',figures.eligibility(result['project'],dominance['comparisons']))
        result['completion_bounds']=effect_bounds(result)
        put(report_dir+'metrics.json',result)
        if run not in ('cal1','ref1'):
            put(report_dir+'mechanism.svg',figures.mechanism(result,chains))
            for name,svg in figures.overview(result,records).items():
                put(report_dir+name,svg)
        reports[run]=result
        observed.extend(records)
    sealed={r['id'] for r in statuses if r['state']=='sealed'}
    check(set(uniq(observed))==sealed=={a['assignment'] for a in agents if a['assignment']}, 'population drift')
    check(set(votes)<=sealed and (rehearsal or sealed==set(votes)), 'expert coverage')
    template=set(load(root/TEMPLATE))
    check(all(set(x)==template for x in adjudicated),'results schema')
    put('results.jsonl',adjudicated)
    put('measurements/checkpoints.json',resume)
    put('evidence/receipts.jsonl',links)
    put('first-patches.jsonl',patchlog)
    money=costs(root,reports,observed)
    if fresh:money['per_run']['fresh02']=dict(probe=fresh['sealed'])
    inference=stats.inference(reports)
    put('measurements/inference.json',inference)
    put('measurements/budget.json',money)
    put('measurements/repeated-tests.json',repeats)
    view=dict(reports=reports,terminal=fresh,agents=agents,observations=observed,panels=panels,inference=inference,
              votes=votes,cohort=cohort,scope=enrolled,second_screen=screen2,field=field,ledger=statuses,budget=money,repeats=repeats)
    return files,view
