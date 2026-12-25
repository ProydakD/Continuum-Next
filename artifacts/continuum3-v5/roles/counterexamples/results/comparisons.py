"""Дополнительные контрасты III, V, VI и передачи. Чтение только передаваемых проекций."""
from collections import Counter, defaultdict
from math import exp, log
from pathlib import Path
from statistics import median, mean
import gzip
import json
import sys


def read(path):
    return json.loads(path.read_bytes())


def rows(path):
    with (gzip.open(path, 'rb') if path.suffix=='.gz' else path.open('rb')) as stream:
        for line in stream:
            yield json.loads(line)


def models(p):
    tasks, stats, examples = defaultdict(dict), defaultdict(Counter), []
    rules = {(r['case'],r['world']):r['rule'] for r in rows(p/'rules.jsonl')}
    # Верифицируем подсказку на открытых B, но не подменяем ею измерение.
    suggested = 0
    for cert in rows(p/'certs.jsonl'):
        if cert['variant'] not in ('grid','extra'):
            continue
        for i,mirror in enumerate(cert['mirrors']):
            rule = rules[cert['case'],f'm{i}']
            assert rule['probe']==mirror['probe'] and rule['supports']==mirror['supports']
            suggested += 1
    for r in rows(p/'observations.jsonl.gz'):
        if r['family'] in ('A','B'):
            key = (r['role'],r['case'],r['variant'])
            tasks[key][r['analysis_branch'],r['world']] = r
    for (role,case,kind), task in tasks.items():
        def pair(branch):
            return [task[branch,k] for k in ('m0','m1')]
        def valid(branch):
            return all(r['valid'] for r in pair(branch))
        def right(branch):
            return all(r['correct'] for r in pair(branch))
        def bodies(branch):
            return [r['body_sha256'] for r in pair(branch)]
        z=stats[role+'/'+kind]
        z.update(n=1, full_sql=bodies('FULL')==bodies('SQL'),
                 adaptive_full=bodies('ADAPTIVE')==bodies('FULL'),
                 adaptive_one=bodies('ADAPTIVE')==bodies('ONE'),
                 joint_adaptive_txt=valid('ADAPTIVE') and valid('TXT'),
                 joint_both_correct=right('ADAPTIVE') and right('TXT'))
        for a in ('TXT','RAW','ADAPTIVE','FULL','SQL','TXT_RULE','ONE','EMPTY','NOISE'):
            z[a+'_valid'] += valid(a)
            z[a+'_right'] += right(a)
        if kind in ('grid','extra'):
            assert valid('TXT')
            assert len({r['valid'] for r in task.values() if r['analysis_branch']!='TXT'})==1
            if not valid('ADAPTIVE'):
                assert not any(r['dispatched'] for r in task.values() if r['analysis_branch']!='TXT')
                z['not_sent_non_txt'] += 1
        for k in ('m0','m1'):
            if kind not in ('grid','extra'):
                continue
            assert rules[case,k] is not None
            if task['FULL',k]['valid'] and task['SQL',k]['valid'] and (
                task['FULL',k]['correct'] != task['SQL',k]['correct']):
                names=('ADAPTIVE','FULL','SQL')
                assert len({task[a,k]['body_sha256'] for a in names})==1
                assert len({task[a,k]['dispatch_id'] for a in names})==3
                examples.append(dict(case=case, world=k, role=role,
                    rule=rules[case,k], body_sha256=task['FULL',k]['body_sha256'],
                    choices={a:task[a,k]['choice'] for a in names}))
    return dict(pairs=stats, discrepancies=examples, B_hints_equal_certificate=suggested)


def timing(p):
    profiles, counts=defaultdict(lambda:defaultdict(list)), Counter()
    for r in rows(p/'runs.jsonl'):
        a=r['branch']
        assert not r['failure']
        elapsed=r['elapsed_ns']
        # Только чувствительность: вычитаем ИЗМЕРЕННУЮ загрузку следующего процесса;
        # остаётся цена открытия и восстановления, это не замер без перезапуска.
        restarts=sum(s['startup_ns'] for s in r['segments'][1:])
        assert elapsed-restarts==sum(s['elapsed_ns'] for s in r['segments'])
        profiles['all'][r['project'],a].append(elapsed)
        profiles['minus_startup'][r['project'],a].append(elapsed-restarts)
        counts[a+'_ns']+=elapsed
        counts[a+'_restart_ns']+=restarts
    output={}
    for name,q in profiles.items():
        projects=sorted({p for p,a in q})
        ratios=[median(q[t,'FULL'])/median(q[t,'SQL']) for t in projects]
        output[name]=dict(n=len(projects), geometric_ratio=exp(mean(map(log,ratios))),
                          slower=sum(r>1 for r in ratios), minimum=min(ratios), maximum=max(ratios))
    return dict(contrasts=output, totals=counts)


def projects(data):
    out={}
    for split in ('dev','check','refusal','final'):
        p=data/('assignments/VI' if split=='final' else 'checks/VI/'+split)
        roster=read(p/'roster.json')
        z=defaultdict(dict)
        for r in roster.values():
            z[r['role']+'/'+r['world']][r['branch']]=r['body_hash']
        out[split]=dict(body_equal={k:dict(FULL_SQL=a['FULL']==a['SQL'],EMPTY_LOCAL=a['EMPTY']==a['LOCAL'])
                                    for k,a in z.items()})
        if split=='final':
            continue
        tests={}
        for r in rows(p/'trials.jsonl'):
            label=roster[r['label']]
            k=label['role']+'/'+label['branch']
            tests[k]=dict(accepted=r['accepted'],action=r['first']['action'],
                          useful=r['probe']['useful'], first_output=r['actions'][0]['output'],
                          history=r['history_sha256'],patch=r['first']['patch_sha256'])
        out[split]['trials']=tests
    cal=read(data/'checks/VI/independent/calibration.json')
    out['calibration']={x['case']:{r['role']:dict(visible=r['visible'],hidden=r['hidden'],
                         passed=r['hidden_passed'],n=x['hidden_n'],ok=r['ok'],patch=r['patch_sha256'])
                         for r in x['calibration']} for x in cal['cases']}
    return out


def handoff(p):
    result={}
    for a in ('FULL','SQL','EMPTY'):
        s=(p/f'{a}-restart.json').read_bytes()
        assert s==(p/f'{a}-continuous.json').read_bytes()
        if a=='FULL':
            assert s==(p/'SQL-restart.json').read_bytes()
        result[a]=read(p/'program.json')['comparisons'][a]
        result[a]['gates']={x['step']:x['decision']['eligible'] for x in json.loads(s)
                            if 'eligible' in x['decision']}
        result[a]['after_withdraw']={r['key']:r['action'] for x in json.loads(s)
                                    if x['step']=='withdraw' for r in x['decision']['selection']}
    for r in read(p/'model/score.json'):
        result[r['role']+'/'+r['branch']]=dict(first=r['first_probe'],basis=r['probe_reason'],
            patch=r['first_patch'],success=r['accepted'],safe_stop=r['safe_stop'],
            bodies={x['phase']:x['body_sha256'] for x in r['sessions']})
    return result


def advice(p):
    z=read(p/'controls.json')['controls']
    controls={a:sum(int(r['native_unchanged']) for r in rr) for a,rr in z.items()}
    checks=[read(p/f'check-{s}.json') for s in ('I','II','IV')]
    return dict(controls_unchanged=controls, cases=sum(r['cases'] for r in checks),
                network=[r['network_calls'] for r in checks],
                parity=all(r['all_trajectories_equal'] for r in checks))


if __name__=='__main__':
    root=Path(sys.argv[1])
    out=dict(III=models(root/'checks/III'), V=timing(root/'runs/V'),
             VI=projects(root), journey=handoff(root/'journey'), adviser=advice(root/'checks/adviser'))
    print(json.dumps(out,ensure_ascii=False,indent=2,sort_keys=True))
