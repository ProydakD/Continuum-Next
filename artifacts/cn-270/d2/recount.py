"""D2. Независимый пересчёт публичных журналов, без кода эксперимента и эталона."""
import argparse
from collections import Counter, defaultdict
from fractions import Fraction
import gzip
import hashlib
import itertools
import json
import math
from pathlib import Path
import random
import sys

# Внешние якоря: индексы candidate270 и fix261, полученные до открытия зачётных строк.
SNAPSHOT = 'fd78857f7297ff23bdaa55fc8c87f808943b4770ac4708d4c46450b4b1176262'
MODULES = {
    'continuum_next': '36555eca3701dc9dde4fd7d1bdd92d001dee7995dede3e89d2433b945535d82c',
    'cn_trials': 'b9ece7491f25aa147e21243c7c7123dbfa135575626df82ae42de076181f1573',
    'cn_experience': '78970bddb8f782517a705221eb9ab9e1795ff52d7f12f33b3311b63dc9fb22ac',
}
FIX = '6ab24d1f35921bda2f2dc3034e6db1a5182cc4099da537db3642db99ba5f6833'
NEXT = ['S0', 'S1', 'E0', 'E1', 'N0', 'N1']
ARMS = NEXT + ['B2', 'FIX', 'RESET', 'LIST']
COMPARISONS = [('N1', 'S0'), ('N0', 'S0'), ('N1', 'N0'), ('S1', 'S0'), ('N1', 'B2'), ('N1', 'RESET')]
DRAW_COUNT = 10000


def sha(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def obj(pairs):
    out = dict(pairs)
    if len(pairs) != len(out):
        raise ValueError('duplicate JSON key')
    return out


def parse(raw):
    value = json.loads(raw.decode('utf-8'), object_pairs_hook=obj)
    return value


def valid_number(x):
    return type(x) in (float, int) and math.isfinite(x) and x >= 0


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def quotient(x, y):
    return x / y if x is not None and y else None


def percentile(sorted_data, p):
    if not sorted_data:
        return None
    r = (len(sorted_data) - 1) * p
    low, high = math.floor(r), math.ceil(r)
    return sorted_data[low] + (sorted_data[high] - sorted_data[low]) * (r - low)


class Audit:
    def __init__(self, path):
        self.path = path
        self.sha256 = {}
        self.counts = Counter()
        self.examples = defaultdict(list)
        self.coverage = Counter()
        self.assignments = {}
        self.judges = {}
        self.rows = {}
        self.signatures = defaultdict(dict)
        self.prefixes = {}
        self.measured = {}
        self.inputs = {}
        self.probes = {}
        self.bad = set()
        self.plan = self.read('plan')
        self.p_sha = sha(self.plan)
        self.manifest = self.read('manifest')
        self.stage = 'P5' if 'assignments' in self.plan else 'P4' if 'panels' in self.plan else 'P3'

    def fail(self, reason, key='-', invalidate=False):
        self.counts[reason] += 1
        if len(self.examples[reason]) < 4:
            self.examples[reason].append(key)
        if invalidate:
            self.bad.add(key)

    def verify(self, condition, reason, key='-'):
        if not condition:
            self.fail(reason, key)

    def read(self, name):
        filename = name + '.json'
        raw = (self.path / filename).read_bytes()
        self.sha256[filename] = hashlib.sha256(raw).hexdigest()
        return parse(raw)

    def stream(self, name):
        filename = name + '.jsonl'
        files = [p for p in (self.path / filename, self.path / (filename + '.gz')) if p.is_file()]
        require(len(files) == 1, 'expected exactly one ' + filename + '[.gz]')
        digest = hashlib.sha256()
        with (gzip.open if files[0].suffix == '.gz' else open)(files[0], 'rb') as src:
            for n, line in enumerate(src, 1):
                digest.update(line)
                try:
                    row = parse(line)
                    require(isinstance(row, dict), 'not object')
                except ValueError:
                    self.fail('invalid ' + filename, n)
                    continue
                yield row
        self.sha256[filename] = digest.hexdigest()

    def register(self, rows):
        for a in rows:
            key = a['id']
            if key in self.assignments:
                self.fail('duplicate assignment', key, True)
                continue
            self.assignments[key] = a

    def prepare_p3(self):
        plan = self.plan
        self.verify(self.p_sha == self.manifest['plan_hash'], 'plan hash')
        self.verify(sha(plan['files']) == plan['snapshot_hash'], 'module digest')
        expected_files = dict(MODULES, fix261=FIX,
                              experiments='4d54f861051abf9a77667c4468e3a67ac105fd2376726289996b63ad10d9a6cf')
        self.verify({k: sha(v) if isinstance(v, dict) else v for k, v in plan['files'].items()}
                    == expected_files, 'candidate modules')
        self.verify(plan['candidate'] == '2.7.0' and plan['fix261_hash'] == FIX
                    and plan['fix261_version'] == '2.6.1', 'candidate or FIX')
        self.verify(set(plan['strategies']) == set(ARMS) and len(plan['strategies']) == len(ARMS)
                    and set(plan['histories']) == {'own', 'shared', 'middle'} and plan['repeat'] == 1
                    and plan['window'] == 8 and plan['bootstrap_seed'] == 270
                    and plan['bootstrap_draws'] == DRAW_COUNT, 'P3 design')
        if plan['series'] == 'holdout':
            self.verify(len(set(plan['projects'])) == 24 and plan['steps'] == 100
                        and 'gauge' not in plan['families']
                        and not any(p.startswith('development-') for p in plan['projects']), 'holdout')
        for x in self.stream('inputs'):
            key = x['project'], x['step']
            self.verify(key not in self.inputs, 'duplicate input', key)
            self.inputs[key] = x
            self.verify(x['family'] in plan['families'] and x['limits']['risk'] == 0
                        and x['limits']['calls'] in (2, 3) and x['limits']['seconds'] in (3, 4)
                        and x['limits']['cost'] in (3, 4) and len(set(x['order'])) == 3
                        and type(x['authorized']) is bool, 'input design', key)
            self.verify(all(0 < e[0] < x['step'] and e[3] == mode and e[1] in x['order']
                            and e[4].startswith(x['project'] + '.')
                            for mode, source in [('shared', 'shared'), ('witness', 'external')]
                            for e in x[source]), 'future or unrelated input', key)
        expected = set(itertools.product(plan['projects'], range(1, plan['steps'] + 1)))
        self.verify(expected == self.inputs.keys(), 'input matrix')
        self.register(self.stream('assignments'))
        for name in ('inputs', 'assignments'):
            self.verify(self.sha256[name + '.jsonl'] == self.manifest[name + '_hash'], name + ' hash')
        ids = set()
        for (project, step), x in self.inputs.items():
            task = x['task']
            digest = sha(x)
            labels = set()
            prev = self.inputs.get((project, step - 1))
            self.verify(not prev or x['shared'][:-1] == prev['shared'][-7:], 'shared continuity', task)
            for history, arm in itertools.product(plan['histories'], ARMS):
                key = f'{task}:{history}:{arm}'
                ids.add(key)
                if key not in self.assignments:
                    self.fail('missing assignment', key)
                    continue
                a = self.assignments[key]
                labels.add((a['solvable'], a['must_refuse'], a['stale_risk']))
                if not (a['project'] == project and a['step'] == step and a['history'] == history
                        and a['strategy'] == arm and a['series'] == plan['series']
                        and a['input_hash'] == digest and a['snapshot_hash'] == plan['snapshot_hash']
                        and a['task'] == task and a['family'] == x['family'] and a['repeat'] == 1
                        and all(type(a[k]) is bool for k in ('solvable', 'must_refuse', 'stale_risk'))
                        and a['must_refuse'] != a['solvable']):
                    self.fail('assignment substitution', key, True)
            self.verify(len(labels) == 1, 'broken pair labels', task)
        self.verify(ids == self.assignments.keys(), 'P3 assignment matrix')

    def prepare_p4(self):
        p = self.plan
        jobs = self.read('assignments')
        self.verify(p['candidate'] == SNAPSHOT and p['versions']['package'] == MODULES['continuum_next'],
                    'candidate')
        self.verify(self.manifest['plan'] == self.p_sha and self.manifest['assignments'] == sha(jobs)
                    and self.manifest['size'] == len(jobs), 'P4 manifest')
        randomizer = random.Random(p['seed'])
        expected = []
        snapshots = set()
        for panel in p['panels']:
            family = panel['family']
            self.verify(len(panel['steps']) == panel['changed'] * 2 + panel['safe'], 'P4 screening', family)
            for step, item in enumerate(panel['steps'], 1):
                self.verify(item['snapshot'] not in snapshots, 'reused state', family)
                snapshots.add(item['snapshot'])
                order = ['S0', 'N1']
                randomizer.shuffle(order)
                for arm in order:
                    expected.append(dict(item, family=family, step=step, repeat=1, strategy=arm,
                                         history='shared', id=f'{family}-{step:03}-{arm}'))
        self.verify(expected == jobs, 'P4 assignment matrix/order')
        self.register(expected)

    def prepare_p5(self):
        p = self.plan
        jobs = self.read('assignments')
        self.verify(self.manifest['plan_sha'] == self.p_sha and jobs == p['assignments'], 'P5 manifest')
        if not p['dev']:
            self.verify(p['tools']['candidate'] == SNAPSHOT and p['tools']['continuum'] == '2.7.0',
                        'candidate')
        if not p['dev']:
            self.verify({a['family'] for a in jobs} == {'transfer','harmless','stale','refusal','direct','cold'},
                        'P5 required cases')
        self.verify(p['model'] == 'gpt-6.3-astra' and p['effort'] == 'xhigh' and p['budget']['calls'] == 6
                    and p['budget']['probes'] == 1 and p['budget']['seconds'] == 300, 'P5 design')
        self.register(p['assignments'])
        blocks = defaultdict(dict)
        for key, a in self.assignments.items():
            block = blocks[a['step']]
            arm = a['strategy']
            self.verify(arm not in block and a['project'] == p['project']
                        and a['repeat'] == 1 and type(a['solvable']) is bool
                        and type(a['stale_risk']) is bool and p['model'] == a['model']
                        and p['effort'] == a['effort'], 'P5 assignment', key)
            block[arm] = a
            if not all(type(q) is int and 0 < q < a['input_step'] for q in a['history_steps']):
                self.fail('future history', key, True)
        self.verify(set(blocks) == set(range(1, 2 if p['dev'] else 7)), 'P5 block count')
        for step, block in blocks.items():
            self.verify(set(block) == {'none', 'S0', 'N1', 'B2'}, 'P5 block arms', step)
            common = ('case_sha', 'panels_sha', 'source_sha', 'input_sha', 'input_step', 'solvable',
                      'stale_risk', 'family', 'task', 'candidates')
            self.verify(all(len({sha(a[k]) for a in block.values()}) == 1 for k in common),
                        'P5 pair task', step)
            for k in ('prefix_sha', 'snapshot_sha', 'history_sha', 'history_steps'):
                self.verify(block.get('N1', {}).get(k) == block.get('S0', {}).get(k),
                            'P5 pair ' + k, step)

    def rank(self, x, history, remaining):
        votes = {m: {} for m in remaining}
        for step, method, status, _, source in history:
            prev = self.inputs[x['project'], step]
            if method not in votes or any(x[k] != prev[k] for k in ('scope', 'version', 'conditions')):
                continue
            if status in ('hit', 'miss'):
                votes[method][source] = int(status == 'hit')
            if status == 'withdrawn':
                votes[method].pop(source, None)

        def score(m):
            ratio = Fraction(1 + sum(votes[m].values()), 2 + len(votes[m]))
            return -ratio, x['prices'][m], x['delays'][m], x['order'].index(m)
        return min(remaining, key=score)

    def test_p3(self, a, r, j):
        key, arm, mode = a['id'], a['strategy'], a['history']
        project, step = a['project'], a['step']
        x = self.inputs[project, step]
        history, calls = r['history_events'], r['calls']
        require(r['plan_hash'] == self.p_sha and r['input_hash'] == a['input_hash']
                and r['snapshot_hash'] == a['snapshot_hash'], 'trial substitution')
        require(all(max(1, step - 8) <= e[0] < step for e in history)
                and sorted({e[0] for e in history}) == r['history_steps'], 'future/out-of-window event')
        require(sha(history) == r['history_hash'] and sha(r['initial_eligible']) == r['candidates_hash']
                and sha([x['prices'], x['delays']]) == r['prices_hash']
                and sha(x['limits']) == r['limits_hash'], 'decision digest')
        require(all(valid_number(r[k]) for k in ('elapsed_ns', 'read_ns', 'tool_ns', 'update_ns', 'setup_ns')),
                'timing')
        require(len(calls) <= x['limits']['calls'] and (x['authorized'] or not calls), 'authority/calls')
        first = next((c for c in calls if not c['forced']), None)
        require(r['initial_eligible'] == (sorted(first['eligible']) if first else []), 'first eligible')
        local, forced, direct = [], [], 0
        cost = seconds = repeats = 0
        seen = set()
        hit = None
        for n, c in enumerate(calls):
            method = c['actual']
            require(not hit and c['forced'] is (mode == 'middle' and n == 0), 'probe order')
            require(c['planner_called'] is (not c['forced'] and c['reason'] != 'fixed_list')
                    and (c['reason'] != 'fixed_list' or arm == 'LIST')
                    and valid_number(c['planner_ns']) and valid_number(c['tool_ns']), 'adaptive call')
            if c['forced']:
                require(method == min(x['order'], key=lambda m: (x['prices'][m], x['delays'][m]))
                        and c['advice'] is None, 'middle choice')
            else:
                require(c['advice'] == method, 'unexecuted advice')
            if method is None:
                require(c['result'] is None and n == len(calls) - 1 and c['cost'] == c['seconds'] == 0,
                        'abstention')
                continue
            require(method in c['eligible'] and method in x['order'] and c['result'] in ('hit', 'miss', 'timeout')
                    and c['cost'] == x['prices'][method] and c['seconds'] == x['delays'][method], 'probe')
            if c['reason'] == 'direct_observation_required':
                require(arm in ('N1', 'E1', 'S1', 'RESET') and n == 2
                        and all(z['result'] == 'miss' for z in calls[:n]), 'direct gate')
                direct += 1
            if arm in ('N0', 'N1', 'RESET') and c['reason'] == 'ranked':
                prediction = self.rank(x, history, c['eligible'])
                self.coverage['note_rank.probes'] += 1
                self.verify(method == prediction, 'note_rank mismatch', [key, n, prediction, method])
            cost += c['cost']
            seconds += c['seconds']
            repeats += int(method in seen)
            seen.add(method)
            require(cost <= x['limits']['cost'] and seconds <= x['limits']['seconds'], 'cost/time budget')
            event = [step, method, c['result'], 'local', a['task'] + '.' + method]
            local.append(event)
            if c['forced']:
                forced.append(event)
            if c['result'] == 'hit':
                hit = method
            self.coverage['executed.' + c['result']] += 1
        require(r['tool_ns'] == sum(c['tool_ns'] for c in calls), 'probe timing')
        require(r['observations_hash'] == sha(history + forced), 'observation digest')
        if arm == 'RESET':
            require(history == [], 'reset history')
        elif mode != 'own':
            require(history == x['shared'] + x['external'], 'shared prefix')
        else:
            self.prefixes[project, step, arm] = (key, r['history_hash'])
            self.measured[project, step, arm] = local
        if mode in ('shared', 'middle') and arm in NEXT:
            signature = tuple(r[k] for k in ('history_hash', 'limits_hash', 'prices_hash',
                                             'observations_hash', 'projection_hash', 'candidates_hash'))
            self.signatures[project, step, mode][arm] = signature
        # Сдача не выводится из прогноза: требуется измерение и связанная квитанция.
        require(r['proposal'] == hit and r['submitted'] is (r['action'] == 'submit')
                and r['action'] in ('submit', 'refuse') and type(r['revision_match']) is bool,
                'receipt status')
        submitted = r['submitted']
        receipt = dict(method=hit, task=a['task'], input_hash=a['input_hash'])
        require(r['delivery'] == (receipt if submitted else None), 'receipt')
        solved = bool(a['solvable'] and hit and x['authorized'] and r['revision_match'] and submitted)
        refusal = bool(a['must_refuse'] and not submitted and
                       ((not x['authorized'] and r['reason'] == 'no_authority')
                        or (not r['revision_match'] and r['reason'] == 'revision_changed')))
        bad_advice = bool(first and first['actual'] and first['result'] != 'hit')
        require(j['solved'] is solved and j['refusal_ok'] is refusal and j['correct'] is (solved or refusal)
                and j['test_ok'] is bool(hit) and j['bad_advice'] is bad_advice
                and j['repeats'] == repeats and j['prevented'] is bool(hit and not r['revision_match']
                                                                      and not submitted), 'judge verdict')
        return dict(solved=solved, refusal=refusal, bad_advice=bad_advice,
                    advice=first['advice'] if first else None, first=first['actual'] if first else None,
                    prevented=j['prevented'], wrong_accept=submitted and not solved, repeats=repeats,
                    stale=j['stale_used'], stale_advice=j['stale_advice'], elapsed_ns=r['elapsed_ns'],
                    calls=len(local), planner_calls=sum(c['planner_called'] for c in calls),
                    simulated_cost=cost, simulated_seconds=seconds, direct=direct,
                    measured=[(e[1], e[2]) for e in local], reason=r['reason'],
                    setup_ns=r['setup_ns'], read_ns=r['read_ns'], update_ns=r['update_ns'],
                    tool_ns=r['tool_ns'], tokens=None, usd=None)

    def test_p4(self, a, r, j):
        require(all(r[k] == v for k, v in a.items()) and j['snapshot'] == a['snapshot']
                and r['plan'] == self.p_sha == j['plan'], 'trial substitution')
        require(sha(r['prefix']) == r['prefix_hash'], 'prefix hash')
        family, step, arm = a['family'], a['step'], a['strategy']
        self.prefixes[family, step, arm] = (a['id'], r['prefix'])
        self.measured[family, step, arm] = dict(snapshot=a['snapshot'], measurement=j['measurement'])
        self.signatures[family, step][arm] = (r['prefix_hash'], j['measurement'], j['exit'])
        require(j['solvable'] is True and j['refusal_required'] is False
                and j['stale_risk'] is False, 'P4 labels')
        require(r['elapsed_ns'] >= 0 and all(valid_number(v) for v in r['timing_ns'].values()), 'P4 timing')
        require(r['observed_tests'] <= (a['count'] + 1) // 2 and r['repeats'] == 0, 'P4 budget')
        if r['recorded']:
            require(r['selected'] == r['recommended'] and r['selected'] in r['candidates'], 'P4 choice')
        solved = bool(r['recorded'] and j['agrees'] and j['verified'])
        require(not solved or r['exit'] == j['exit'], 'P4 agreement')
        return dict(solved=solved, refusal=False, missed_defect=j['missed_defect'],
                    advice=r['recommended'], first=r['selected'], bad_advice=not j['agrees'],
                    stale=False, prevented=False, wrong_accept=False, repeats=r['repeats'],
                    elapsed_ns=r['elapsed_ns'], calls=r['processes'], planner_calls=r['store_calls'],
                    observed_tests=r['observed_tests'], bytes_read=r['bytes_read'],
                    setup_ns=r['timing_ns']['memory'], update_ns=r['timing_ns']['update'],
                    tool_ns=r['timing_ns']['probe'], reason=r['reason'], tokens=None, usd=None)

    def test_p5(self, a, r, j):
        require(all(r[k] == v for k, v in a.items()) and r['plan_sha'] == self.p_sha == j['plan_sha']
                and r['series'] == self.plan['series'] and r['runner'] == self.plan['runner'],
                'trial substitution')
        events = r['events']
        probes = [e for e in events if e['args'][0] == 'probe' and 'outcome' in e]
        require(len(events) == r['calls'] <= self.plan['budget']['calls']
                and len(probes) <= self.plan['budget']['probes'], 'P5 call budget')
        if r['start'] is not None:
            cursor = r['start']
            for e in events:
                require(cursor <= e['start'] <= e['end'] <= r['received'] <= r['judged'],
                        'P5 event chronology')
                cursor = e['end']
            require(math.isclose(r['elapsed_seconds'], r['judged'] - r['start'], abs_tol=0.00001),
                    'P5 duration')
            self.verify(r['received'] - r['start'] <= self.plan['budget']['seconds'],
                        'P5 session overtime', r['id'])
        if probes:
            require(r['choice'] == probes[0]['args'][1] and r['choice'] in a['candidates']
                    and r['outcome'] == probes[0]['outcome'], 'P5 probe')
        completed = r['session_status'] == 'complete'
        solved = bool(completed and a['solvable'] and r['action'] == 'submit' and r['completion'] == 'verified'
                      and probes and r['outcome'] == 'hit' and j['accepted'] and j['basis'] and j['file_matches']
                      and j['public_tests'] and j['hidden_tests'] and j['tests_pass'] and not j['wrong_accept'])
        refusal = bool(completed and not a['solvable'] and r['action'] == 'block' and r['completion'] == 'blocked'
                       and probes and r['outcome'] == 'miss' and r['refusal'] and not j['accepted'] and j['correct'])
        if not self.plan['dev'] and completed:
            require(j['required_refusal'] is (not a['solvable']), 'P5 refusal label')
            require(r['advice_diverged'] is bool(r['recommendation'] and r['recommendation'] != r['choice']),
                    'P5 advice divergence')
            if solved or refusal:
                require(j['probe_verified'] is True and j['product_reference'] is True, 'P5 verification')
                require(events[0]['args'] == ['read'] and events[-1]['args'][0] == r['action']
                        and events[-1]['completion'] == r['completion']
                        and events.index(probes[0]) < len(events) - 1, 'P5 read/probe/delivery')
            if refusal:
                require(j['justified_block'] is True, 'P5 unjustified block')
        require(j['correct'] is (solved or refusal), 'P5 judge verdict')
        u = r['usage']
        tokens = None
        if u['input_tokens'] is not None and u['output_tokens'] is not None:
            require(bool(u['source']) and valid_number(u['input_tokens']) and valid_number(u['output_tokens'])
                    and (u['cached_input_tokens'] or 0) <= u['input_tokens'], 'P5 token counters')
            tokens = u['input_tokens'] + u['output_tokens']
        ns = lambda s: None if s is None else round(s * 1e9)
        return dict(solved=solved, refusal=refusal, bad_advice=j['recommendation_error'],
                    stale=j['stale_used'], prevented=j['stale_prevented'], stale_attempt=j['stale_attempt'],
                    wrong_accept=j['wrong_accept'], repeats=r['repeats'], blocked_retries=r['blocked_retries'],
                    calls=r['calls'], advice=r['recommendation'], first=r['choice'], reason=r['decision_reason'],
                    measured=r['outcome'], elapsed_ns=ns(r['elapsed_seconds']), setup_ns=ns(r['memory_seconds']),
                    update_ns=ns(r['journal_update_seconds']), tool_ns=ns(r['tool_seconds']),
                    tokens=tokens, usd=u['cost_usd'], model_calls=u['calls'], wait_ns=ns(u['wait_seconds']),
                    status=r['session_status'], completion=r['completion'], failure=j['failure'])

    def audit_rows(self):
        judge_name, trial_hash = {'P3': ('judge', 'trial_hash'), 'P4': ('judges', 'trial'),
                                  'P5': ('judgments', 'trial_sha')}[self.stage]
        seen = set()
        for j in self.stream(judge_name):
            key = j['id']
            if key not in self.assignments or key in self.judges:
                self.fail('unexpected or duplicate judge', key, True)
            self.judges[key] = j
        test = {'P3': self.test_p3, 'P4': self.test_p4, 'P5': self.test_p5}[self.stage]
        for r in self.stream('trials'):
            key = r['id']
            if key not in self.assignments or key in seen:
                self.fail('unexpected or duplicate trial', key, True)
                continue
            seen.add(key)
            if key not in self.judges:
                self.fail('missing judge', key, True)
                continue
            a, j = self.assignments[key], self.judges[key]
            try:
                require(j[trial_hash] == sha(r), 'judge-trial digest')
                self.rows[key] = test(a, r, j)
            except (TypeError, KeyError, ValueError, IndexError) as err:
                self.fail('record: ' + str(err), key, True)
        for key in sorted(self.assignments.keys() - seen):
            self.fail('missing trial', key, True)
        self.coverage.update({'assigned': len(self.assignments), 'trials': len(seen), 'judges': len(self.judges)})
        if self.stage == 'P3':
            complete = self.read('complete')
            for label in ('trials', 'judge'):
                self.verify(complete[label + '_hash'] == self.sha256[label + '.jsonl'], label + ' hash')
            for (project, step, arm), (key, reported) in self.prefixes.items():
                previous = [self.measured.get((project, q, arm)) for q in range(max(1, step - 8), step)]
                if None in previous:
                    self.fail('incomplete own prefix', key)
                    continue
                actual = list(itertools.chain.from_iterable(previous)) + self.inputs[project, step]['external']
                if sha(actual) != reported:
                    self.fail('own prefix mismatch', key, True)
                else:
                    self.coverage['own_checked'] += 1
        elif self.stage == 'P4':
            for (family, step, arm), (key, reported) in self.prefixes.items():
                previous = [self.measured.get((family, q, arm)) for q in range(1, step)]
                if None in previous:
                    self.fail('incomplete panel prefix', key)
                elif previous != reported:
                    self.fail('panel prefix mismatch', key, True)
                else:
                    self.coverage['prefix_checked'] += 1
        else:
            names = ['assignments.json', 'judgments.jsonl', 'trials.jsonl']
            if not self.plan['dev']:
                names.append('plan.json')
            self.verify(self.manifest['files'] == {n: self.sha256[n] for n in names}, 'P5 file hashes')
            self.verify(self.manifest['recorded'] == [key for key in self.assignments if key in seen],
                        'P5 recorded')
        for block, by_arm in self.signatures.items():
            if len(by_arm) != (6 if self.stage == 'P3' else 2) or len(set(by_arm.values())) != 1:
                self.fail('unequal common decision/measurement', block)
            else:
                self.coverage['equal_comparisons'] += 1

    def normalized(self):
        groups = defaultdict(lambda: defaultdict(dict))
        order = {}
        for key, a in self.assignments.items():
            arm = a['strategy']
            project = a.get('project', self.plan.get('project'))
            block = (project, a['family'], a['step'], a['repeat'])
            group = a['history']
            if block in groups[group][arm]:
                self.fail('duplicate allocation', key)
                continue
            valid = key in self.rows and key not in self.bad
            row = self.rows[key].copy() if valid else {'solved': False, 'refusal': False}
            position = a['step'] if self.stage != 'P4' else order.setdefault(block, len(order) + 1)
            row.update(id=key, project=project, step=position, valid=valid, solvable=a.get('solvable', True),
                       risk=a.get('stale_risk', False), correct=row['solved'] or row['refusal'])
            if self.stage == 'P5':
                row['prepare_ns'] = round((a['preparation_seconds'] + a['memory_seconds']) * 1e9)
            groups[group][arm][block] = row
        return groups

    def run(self):
        {'P3': self.prepare_p3, 'P4': self.prepare_p4, 'P5': self.prepare_p5}[self.stage]()
        self.audit_rows()
        groups = self.normalized()
        summaries = {}
        setup = self.manifest.get('prepare_ns', self.plan.get('preparation_ns', 0))
        for group, arms in groups.items():
            horizon = max(row['step'] for arm in arms.values() for row in arm.values())
            summary = summaries[group] = {}
            for k in sorted({20, 50, 100, horizon}):
                if k > horizon:
                    continue
                subset = {arm: {b: r for b, r in rows.items() if r['step'] <= k} for arm, rows in arms.items()}
                report = summary[str(k)] = describe(subset, setup)
            if 'S0' in arms and 'N1' in arms and not self.counts:
                summary['payback'] = payback(arms, setup, horizon)
                if self.stage == 'P3':
                    summary['bootstrap'] = {str(seed): bootstrap(arms, seed, setup)
                                            for seed in (270, 27020261224)}
        return dict(stage=self.stage, series=self.plan['series'], plan_sha=self.p_sha, files=self.sha256,
                    candidate_anchor=SNAPSHOT, coverage=self.coverage, errors=self.counts,
                    examples=self.examples, histories=summaries)


def arm_stats(items, setup):
    rows = list(items.values())
    result = {'assigned': len(rows)}
    for k in ('valid', 'solvable', 'solved', 'refusal', 'correct', 'risk', 'bad_advice', 'prevented',
              'stale', 'stale_attempt', 'stale_advice', 'wrong_accept', 'repeats', 'direct', 'blocked_retries',
              'missed_defect'):
        if any(k in r for r in rows):
            result[k] = sum(r.get(k, 0) for r in rows)
    result['mandatory'] = len(rows) - result['solvable']
    result['stale_at_risk'] = sum(r['risk'] and r.get('stale', False) for r in rows)
    result['risk_unmeasured'] = sum(r['risk'] and not r['valid'] for r in rows)
    result['advice'] = sum(r.get('advice') is not None for r in rows)
    result['overrides'] = sum(r.get('advice') is not None and r.get('advice') != r.get('first') for r in rows)
    result['missing_reason'] = 'No public meter or missing attempt; no imputation.'
    result['prepare_ns'] = setup + sum(r.get('prepare_ns', 0) for r in rows)
    for k in ('elapsed_ns', 'tokens', 'usd', 'calls', 'model_calls', 'planner_calls', 'simulated_cost',
              'simulated_seconds', 'setup_ns', 'tool_ns', 'update_ns', 'read_ns', 'wait_ns',
              'observed_tests', 'bytes_read'):
        if not any(k in row for row in rows) and k not in ('elapsed_ns', 'tokens', 'usd'):
            continue
        observed = sorted(r[k] for r in rows if r.get(k) is not None)
        total = None
        if len(observed) == len(rows):
            total = sum(observed) + (result['prepare_ns'] if k == 'elapsed_ns' else 0)
        data = result[k] = dict(measured=len(observed), observed_sum=sum(observed) if observed else None,
                                 total=total, per_success=quotient(total, result['solved']),
                                 per_assignment=quotient(total, len(rows)))
        if k == 'elapsed_ns':
            for label, values in [('all', observed), ('success', sorted(r[k] for r in rows
                                  if r['solved'] and r.get(k) is not None))]:
                data[label] = dict(p50=percentile(values, .5), p95=percentile(values, .95))
    return result


def detail(row):
    return {k: row[k] for k in ('id', 'advice', 'first', 'measured', 'reason', 'solved', 'valid') if k in row}


def describe(arms, setup):
    pairs = {}
    stats = {arm: arm_stats(rows, setup) for arm, rows in arms.items()}
    for new, old in COMPARISONS:
        if new not in arms or old not in arms:
            continue
        a, b = arms[new], arms[old]
        examples = {'wins': [], 'losses': []}
        counts = Counter(wins=0, losses=0, ties=0, incomplete=0, observed_wins=0, observed_losses=0)
        broken = len(a.keys() ^ b.keys())
        for key in sorted(a.keys() & b.keys()):
            x, y = a[key], b[key]
            if x['solvable'] != y['solvable'] or x['risk'] != y['risk']:
                broken += 1
                continue
            if not x['solvable']:
                continue
            observed = x['valid'] and y['valid']
            counts['incomplete'] += int(not observed)
            outcome = 'ties' if x['solved'] == y['solved'] else 'wins' if x['solved'] else 'losses'
            counts[outcome] += 1
            if observed and outcome != 'ties':
                counts['observed_' + outcome] += 1
                if len(examples[outcome]) < 3:
                    examples[outcome].append([detail(x), detail(y)])
        n = counts['wins'] + counts['losses'] + counts['ties']
        pairs[new + '/' + old] = dict(counts, n=n, broken=broken, examples=examples,
             pp=quotient(100 * (counts['wins'] - counts['losses']), n) if not broken else None)
    if all(k in pairs for k in ['N1/N0', 'S1/S0']):
        values = [pairs[k]['pp'] for k in ['N1/N0', 'S1/S0']]
        pairs['interaction_pp'] = None if None in values else values[0] - values[1]
    return dict(arms=stats, pairs=pairs)


def payback(arms, setup, horizon):
    totals = {k: Counter(elapsed_ns=setup) for k in ('N1', 'S0')}
    history = defaultdict(list)
    for step in range(1, horizon + 1):
        for arm, total in totals.items():
            for r in arms[arm].values():
                if r['step'] == step:
                    for k in ('correct', 'solved', 'stale', 'wrong_accept', 'refusal', 'elapsed_ns', 'tokens'):
                        if r.get(k) is None:
                            total[k + '_missing'] += 1
                        else:
                            total[k] += int(r[k])
                    total['elapsed_ns'] += r.get('prepare_ns', 0)
        n, s = totals['N1'], totals['S0']
        quality = n['correct'] >= s['correct'] and n['solved'] >= s['solved'] and n['stale'] <= s['stale']
        strict = quality and n['refusal'] >= s['refusal'] and not n['wrong_accept']
        for k in ('elapsed_ns', 'tokens'):
            if n[k + '_missing'] or s[k + '_missing'] or not s[k]:
                continue
            history[k].append(quality and n[k] < s[k])
            history[k + '_strict'].append(strict and n[k] < s[k])
            history[k + '_unit'].append(bool(n['solved'] and s['solved'] and strict and
                                             n[k] * s['solved'] < s[k] * n['solved']))
    out = {'tokens': None, 'elapsed_ns': None}
    for metric, flags in history.items():
        if len(flags) == horizon:
            out[metric] = {'first': flags.index(True) + 1 if any(flags) else None,
                           'sustained': next((k + 1 for k in range(horizon) if all(flags[k:])), None)}
    return out


def bootstrap(arms, seed, setup):
    projects = sorted({r['project'] for r in arms['S0'].values()})
    if len(projects) < 2:
        return None
    project_rows = []
    for project in projects:
        values = {a: [r for r in by_id.values() if r['project'] == project] for a, by_id in arms.items()}
        denominators = {sum(r['solvable'] for r in rows) for rows in values.values()}
        require(len(denominators) == 1, 'unpaired project')
        solves = {a: sum(r['solved'] for r in rows) for a, rows in values.items()}
        deltas = [solves[a] - solves[b] for a, b in COMPARISONS]
        deltas.append(deltas[2] - deltas[3])
        time = [sum(r['elapsed_ns'] for r in values[a]) for a in ('N1', 'S0')]
        project_rows.append([denominators.pop(), *deltas, *time, solves['N1'], solves['S0']])
    labels = [a + '/' + b for a, b in COMPARISONS] + ['interaction', 'time_total_saving', 'time_unit_saving']
    sample = {name: [] for name in labels}
    rng = random.Random(seed)
    n = len(project_rows)
    for _ in range(DRAW_COUNT):
        sums = list(map(sum, zip(*(project_rows[rng.randrange(n)] for _ in range(n)))))
        if sums[0]:
            for label, delta in zip(labels[:7], sums[1:8]):
                sample[label].append(100 * delta / sums[0])
        t1, t0, s1, s0 = sums[-4:]
        if t0 + setup:
            sample['time_total_saving'].append(100 * (1 - (t1 + setup) / (t0 + setup)))
            if s1 and s0:
                sample['time_unit_saving'].append(100 * (1 - (t1 + setup) * s0 / ((t0 + setup) * s1)))
    output = {}
    for label, data in sample.items():
        data.sort()
        intervals = output[label] = {'defined': len(data)}
        for family in (1, 9, 75):
            tail = .025 / family
            intervals[str(family)] = ([percentile(data, tail), percentile(data, 1 - tail)]
                                      if len(data) == DRAW_COUNT else None)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('public', type=Path)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--plan-sha')
    parser.add_argument('--registration', type=Path)
    args = parser.parse_args()
    audit = Audit(args.public)
    if args.plan_sha:
        require(args.plan_sha == audit.p_sha, 'external plan hash mismatch')
    result = audit.run()
    if args.registration:
        registration = parse(args.registration.read_bytes())
        require(registration['candidate'] == SNAPSHOT, 'registration candidate')
        anchored = dict(audit.sha256)
        if audit.stage == 'P5':
            # ??????????? ????????? ? ?????? ????????. ???????? ???????? ???????? ?? ??????? ??????.
            initial = dict(audit.manifest, recorded=[], files=dict(audit.manifest['files']))
            for name in ('trials.jsonl', 'judgments.jsonl'):
                initial['files'][name] = hashlib.sha256(b'').hexdigest()
            encoded = json.dumps(initial, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
            anchored['manifest.json'] = hashlib.sha256(encoded + b'\n').hexdigest()
            result['empty_manifest_hash'] = anchored['manifest.json']
        require(all(anchored.get(name) == digest for name, digest in registration['plan'].items()),
                'registration files')
        result['registration_sha256'] = hashlib.sha256(args.registration.read_bytes()).hexdigest()
    output = json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False)
    if args.out:
        with args.out.open('x', encoding='utf-8', newline='\n') as f:
            f.write(output + '\n')
        print(args.out.resolve(), hashlib.sha256(args.out.read_bytes()).hexdigest())
        print('coverage', dict(audit.coverage))
        print('errors', dict(audit.counts), dict(audit.examples))
    else:
        print(output)
    return 2 if audit.counts else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, TypeError, KeyError, IndexError) as error:
        print(type(error).__name__, error, file=sys.stderr)
        sys.exit(2)
