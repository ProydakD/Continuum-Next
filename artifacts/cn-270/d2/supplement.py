"""D2. Дополнительные описательные проверки после первичного расчёта P3/P4."""
import argparse
from collections import Counter, defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import re


def sha(value):
    return hashlib.sha256(json.dumps(value, allow_nan=False, sort_keys=True,
                                     separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def rows(path):
    path_gz = path.with_suffix(path.suffix + '.gz')
    if path_gz.exists() == path.exists():
        raise ValueError('expected one raw file: ' + path.name)
    with (gzip.open(path_gz, 'rb') if path_gz.exists() else path.open('rb')) as stream:
        for line in stream:
            yield json.loads(line)


def p4_repeat(public, repeat):
    data = read(repeat)
    if sha(read(public / 'plan.json')) != data['plan']:
        raise ValueError('P4 plan')
    recorded = defaultdict(dict)
    for r in rows(public / 'trials.jsonl'):
        code = (r['family'], r['step'])
        arm = r['strategy']
        if arm in recorded[code]:
            raise ValueError('duplicate original')
        recorded[code][arm] = sha(r['prefix'])
    seen = set()
    for pair in data['pairs']:
        code = (pair['family'], pair['step'])
        if code in seen or recorded.get(code) != {'S0': pair['prefix'], 'N1': pair['prefix']}:
            raise ValueError('mismatched or duplicate prefix')
        seen.add(code)
        values = pair['projection']
        if (set(values) != {'S0', 'N1'} or values['S0'] != values['N1']
                or re.fullmatch('[0-9a-f]{64}', values['N1']) is None):
            raise ValueError('mismatched projection')
    if seen != set(recorded) or data['repeated_choices'] != 2 * len(seen):
        raise ValueError('repeat coverage')
    return {'repeat_sha': hashlib.sha256(repeat.read_bytes()).hexdigest(), 'matched_prefix_pairs': len(seen),
            'equal_projection_pairs': len(seen), 'operator_count_not_independently_replayed': data['repeated_choices']}


def p3_probes(public):
    x = {item['task']: item for item in rows(public / 'inputs.jsonl')}
    outcomes = defaultdict(Counter)
    for r in rows(public / 'trials.jsonl'):
        task = r['id'].split(':')[0]
        if sha(x[task]) != r['input_hash']:
            raise ValueError('incorrect input')
        for c in r['calls']:
            if c['actual']:
                outcomes[task, c['actual']][c['result']] += 1
    mismatches = [k for k, counter in outcomes.items() if len(counter) > 1]
    matches = Counter()
    inspected = set()
    for row in x.values():
        for step, method, result, _, source in row['shared']:
            task = row['project'] + '.' + str(step)
            if task not in x or step >= row['step'] or source != task + '.' + method:
                raise ValueError('incorrect scheduled source')
            if (task, method) in inspected:
                continue
            inspected.add((task, method))
            public_result = outcomes.get((task, method))
            if public_result:
                matches['confirmed' if result in public_result else 'contradicted'] += 1
            else:
                matches['not_probed' if x[task]['authorized'] else 'unauthorized_for_trial'] += 1
    return dict(observed_methods=len(outcomes), replicated=sum(z.total() > 1 for z in outcomes.values()),
                unequal=len(mismatches), first_unequal=mismatches[:3], shared=matches)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument('p3', type=Path)
    cli.add_argument('p4', type=Path)
    cli.add_argument('repeat', type=Path)
    args = cli.parse_args()
    result = {'P4': p4_repeat(args.p4, args.repeat), 'P3': p3_probes(args.p3)}
    print(json.dumps(result, indent=2))
    if result['P3']['unequal'] or result['P3']['shared']['contradicted']:
        raise SystemExit(2)


if __name__ == '__main__':
    main()
