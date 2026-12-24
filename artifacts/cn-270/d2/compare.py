"""После первичного вывода D2: сопоставление с опубликованными metrics.json."""
from collections import Counter, defaultdict
from pathlib import Path
import argparse
import gzip
import json
import math
import random


def read(folder, name='metrics'):
    return json.loads((folder / (name + '.json')).read_bytes())


def rows(folder, name):
    f = folder / (name + '.jsonl')
    if not f.exists():
        f = f.with_suffix(f.suffix + '.gz')
    with (gzip.open if f.suffix == '.gz' else open)(f, 'rb') as src:
        for r in src:
            yield json.loads(r)


def q(seq, p):
    i = p * (len(seq) - 1)
    return seq[math.floor(i)] * (1 - i % 1) + seq[math.ceil(i)] * (i % 1)


def check(a, b, field):
    group = field.split('/')[0]
    totals[group] += 1
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-8):
            return
    if a != b:
        errors.append((field, a, b))


def compare_p3(public, d2, metrics):
    data = defaultdict(lambda: defaultdict(Counter))
    for j in rows(public, 'judge'):
        task, mode, strategy = j['id'].split(':')
        rec = data[mode][task.split('.')[0]]
        rec[strategy] += j['solved']
    for r in rows(public, 'trials'):
        task, mode, strategy = r['id'].split(':')
        rec = data[mode][task.split('.')[0]]
        rec['time_' + strategy] += r['elapsed_ns']
    prepare = read(public, 'manifest')['prepare_ns']
    total = prepare
    primary = {}
    for mode, series in d2['histories'].items():
        target = metrics['histories'][mode]['horizons']
        for k in ('20', '50', '100'):
            for arm, a in series[k]['arms'].items():
                m = target[k]['arms'][arm]
                name = f'P3/{mode}/{k}/{arm}/'
                for own, theirs in [('assigned','assigned'), ('solved','solved'), ('solvable','solvable'),
                                    ('mandatory','must_refuse'), ('refusal','refusal_ok'), ('correct','correct'),
                                    ('advice','recommended'), ('bad_advice','bad_advice'), ('prevented','prevented'),
                                    ('stale','stale_used'), ('risk','stale_risk'), ('stale_at_risk','stale_at_risk')]:
                    check(a[own], m[theirs], name + own)
                for key in ('tokens', 'usd'):
                    check(a[key]['measured'], m['billing']['measured'], name + key)
                for key in ('calls', 'planner_calls', 'simulated_cost', 'simulated_seconds'):
                    check(a[key]['total'], m['counts']['tool_calls' if key == 'calls' else key], name + key)
                check(a['repeats'], m['counts']['repeats'], name + 'repeats')
                elapsed = a['elapsed_ns']
                if k == '100':
                    total += elapsed['observed_sum']
                for own, theirs in [('observed_sum','elapsed_ns'), ('total','cumulative_ns'),
                                    ('per_assignment','per_assignment_ns'), ('per_success','per_solved_ns')]:
                    check(elapsed[own], m['time'][theirs], name + own)
                for stat in ['p50','p95']:
                    check(elapsed['all'][stat], m['time'][stat+'_ns'], name + stat)
            for pair, a in series[k]['pairs'].items():
                name = f'P3/{mode}/{k}/{pair}/'
                if pair == 'interaction_pp':
                    check(a, target[k]['comparisons']['interaction']['estimate'], name + 'interaction')
                    continue
                m = target[k]['comparisons'][pair]['solved']
                for key in ('wins','losses','ties'):
                    check(a[key], m[key], name + key)
                check(a['pp'], m['difference_pp'], name + 'delta')
        for key in ('first','sustained'):
            check(series['payback']['elapsed_ns'][key],
                  target['100']['comparisons']['N1/S0']['payback']['elapsed_ns'][key],
                  f'P3/{mode}/payback/' + key)
        projects = [data[mode][k] for k in sorted(data[mode])]
        # Стандартный метод choices как контроль чувствительности; знаменатель у всех проектов 90.
        if len(projects) != 24 or sum(1 for a in rows(public, 'assignments') if a['history'] == mode
                                      and a['strategy'] == 'N1' and a['solvable']) != 2160:
            raise ValueError('only 24x100 with 2160 solvable')
        contrast = target['100']['comparisons']
        bootstrap = defaultdict(list)
        rng = random.Random(270)
        for _ in range(10_000):
            draws = rng.choices(projects, k=24)
            for pair in contrast:
                if pair == 'interaction':
                    delta = sum(r['N1'] - r['N0'] - r['S1'] + r['S0'] for r in draws)
                else:
                    a, b = pair.split('/')
                    delta = sum(r[a] - r[b] for r in draws)
                bootstrap[pair].append(100 * delta / 2160)
            n1 = prepare + sum(r['time_N1'] for r in draws)
            s0 = prepare + sum(r['time_S0'] for r in draws)
            bootstrap['saving'].append(100 * (1 - n1 / s0))
        primary[mode] = {}
        for pair, dist in bootstrap.items():
            ref = (contrast['N1/S0']['saving_pct']['elapsed_ns'] if pair == 'saving'
                   else contrast[pair] if pair == 'interaction' else contrast[pair]['solved_pp'])
            dist.sort()
            for mult, label in ((1,'ci95'), (75,'ci_family95')):
                values = [q(dist, tail) for tail in (.025 / mult, 1 - .025 / mult)]
                if pair == 'N1/S0':
                    primary[mode][label] = values
                for a, b in zip(values, ref[label], strict=True):
                    check(a, b, f'P3_bootstrap/{mode}/{pair}/{label}')
    check(total, metrics['run_sum_ns'], 'P3/total')
    return primary


def compare_small(public, d2, metrics, stage):
    p4 = stage == 'P4'
    h = d2['histories']['shared' if p4 else 'shared-prefix']
    terminal = h['16' if p4 else '6']
    binding = ({'solved':'agreed','assigned':'assigned','valid':'assessed','missed_defect':'missed_defects',
                'risk':'stale_risk','repeats':'repeats','mandatory':'required_refusals'} if p4 else
               {'assigned':'n', 'solved':'solved', 'solvable':'solvable', 'correct':'correct',
                'advice':'recommendation','overrides':'advice_diverged', 'bad_advice':'recommendation_error',
                'mandatory':'required_refusals', 'refusal':'correct_refusals', 'valid':'evaluated',
                'risk':'stale_risk','stale':'stale_used','repeats':'repeats','wrong_accept':'wrong_accept',
                'blocked_retries':'blocked_retries','stale_attempt':'stale_attempt','prevented':'stale_prevented'})
    quantiles = {}
    for arm, a in terminal['arms'].items():
        b = metrics['strategies' if p4 else 'arms'][arm]
        prefix = stage + '/' + arm + '/'
        for own, theirs in binding.items():
            check(a[own], b[theirs], prefix + own)
        check(a['calls']['total'], b['node_calls' if p4 else 'tools'], prefix + 'calls')
        check(a['tokens']['total'], b['tokens'], prefix + 'tokens')
        check(a['usd']['per_success'], b['price' if p4 else 'usd_per_success'], prefix + 'price')
        unit = 1 if p4 else 1e9
        check(a['elapsed_ns']['observed_sum'] / unit, b['total_ns' if p4 else 'wall_seconds'], prefix + 'total')
        check(a['elapsed_ns']['per_success'] / unit,
              b['with_preparation_ns_per_success' if p4 else 'seconds_per_success'], prefix + 'per_success')
        data = sorted(r['elapsed_ns' if p4 else 'elapsed_seconds'] for r in rows(public, 'trials')
                      if r['strategy'] == arm)
        quantiles[arm] = {}
        for k in (50,95):
            nearest = data[math.ceil(len(data) * k / 100) - 1]
            check(nearest, b[f'p{k}_ns'] if p4 else b['wall'][str(k)], prefix + f'p{k}')
            quantiles[arm][str(k)] = dict(linear=q(data, k/100), nearest_rank=nearest)
    pair = terminal['pairs']['N1/S0']
    for key in ('wins', 'ties', 'losses'):
        check(pair[key], metrics['pairs' if p4 else 'primary'][key], stage + '/' + key)
    check(pair['pp'], metrics['delta_pp'] if p4 else metrics['primary']['difference_pp'], stage + '/delta')
    check(h['payback']['elapsed_ns' if p4 else 'elapsed_ns_unit']['sustained'],
          metrics['sustained_from'] if p4 else metrics['primary']['breakeven']['seconds'], stage + '/payback')
    return quantiles


if __name__ == '__main__':
    totals, errors = Counter(), []
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('p3', type=Path)
    parser.add_argument('p4', type=Path)
    parser.add_argument('p5', type=Path)
    args = parser.parse_args()
    base = Path(__file__).parent
    intervals = compare_p3(args.p3, read(base, 'p3-first'), read(args.p3))
    methods = {stage: compare_small(folder, read(base, stage.lower() + '-first'), read(folder), stage)
               for stage, folder in [('P4', args.p4), ('P5', args.p5)]}
    print(json.dumps(dict(comparisons=totals, errors=errors, choices_270=intervals,
                          alternative_quantiles=methods), indent=2))
    raise SystemExit(2 if errors else 0)
