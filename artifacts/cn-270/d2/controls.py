"""Копии учебной P3 только в памяти; не обращается к закрытым файлам."""
import argparse
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile

spec = importlib.util.spec_from_file_location('d2audit', Path(__file__).with_name('recount.py'))
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def encode(row):
    return json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode() + b'\n'


class Copy(audit.Audit):
    def __init__(self, path):
        super().__init__(path)
        audit.require(self.plan['series'] == 'development', 'training only')
        self.rows_copy = {name: list(super(Copy, self).stream(name))
                          for name in ('assignments', 'inputs', 'trials', 'judge')}
        self.complete = super().read('complete')

    def stream(self, name):
        return iter(self.rows_copy[name])

    def read(self, name):
        if name == 'complete':
            return self.complete
        return super().read(name)

    def resign_inner_links(self):
        # Имитируем согласованное изменение внутренних контрольных сумм без изменения внешнего плана.
        trials = {r['id']: r for r in self.rows_copy['trials']}
        for j in self.rows_copy['judge']:
            if j['id'] in trials:
                j['trial_hash'] = audit.sha(trials[j['id']])
        for name, rows in self.rows_copy.items():
            value = hashlib.sha256(b''.join(map(encode, rows))).hexdigest()
            self.sha256[name + '.jsonl'] = value
            source = self.complete if name in ('judge', 'trials') else self.manifest
            source[name + '_hash'] = value


def test(path, change, reason):
    copy = Copy(path)
    rows = copy.rows_copy['trials']
    a = next(r for r in rows if r['id'].endswith(':own:N1') and r['submitted'] and r['history_events'])
    if change == 'remove success':
        rows.remove(a)
    elif change == 'duplicate success':
        rows.append(dict(a))
    elif change == 'remove verdict':
        copy.rows_copy['judge'] = [j for j in copy.rows_copy['judge'] if j['id'] != a['id']]
    elif change == 'replace snapshot':
        a['snapshot_hash'] = '0' * 64
    elif change == 'stale receipt':
        a['delivery']['input_hash'] = '0' * 64
    elif change in ('future observation', 'own prefix'):
        if change == 'future observation':
            a['history_events'][0][0] = 1000000
            a['history_steps'] = sorted({r[0] for r in a['history_events']})
        else:
            a['history_events'][0][-1] += '.another'
        a['history_hash'] = a['observations_hash'] = audit.sha(a['history_events'])
    elif change == 'shared prefix':
        a = next(r for r in rows if r['id'].endswith(':shared:N1') and r['history_events'])
        a['history_events'][0][-1] += '.another'
        a['history_hash'] = a['observations_hash'] = audit.sha(a['history_events'])
    elif change == 'comparison':
        a = next(r for r in rows if r['id'].endswith(':middle:S0'))
        a['projection_hash'] = '0' * 64
    elif change == 'missing partner':
        copy.rows_copy['assignments'] = [r for r in copy.rows_copy['assignments'] if r['id'] != a['id']]
    elif change == 'missing elapsed':
        a['elapsed_ns'] = None
    elif change == 'false refusal':
        a['submitted'] = False
        a['delivery'] = None
        a['action'] = 'refuse'
    else:
        raise ValueError(change)
    copy.resign_inner_links()
    out = copy.run()
    audit.require(copy.counts[reason] > 0, f'{change}: {dict(copy.counts)}')
    own = out['histories']['own']
    audit.require('bootstrap' not in own, 'no inference under damage')
    n = own['20']['arms']['N1']
    audit.require(n['assigned'] == (39 if change == 'missing partner' else 40), 'assignment loss')
    if change in ('remove success', 'duplicate success', 'remove verdict', 'replace snapshot',
                  'stale receipt', 'future observation', 'own prefix', 'missing elapsed', 'false refusal'):
        audit.require(n['elapsed_ns']['total'] is None and a['id'] in copy.bad,
                      'missing/excluded assignment not quarantined')
    return dict(case=change, id=a['id'], errors=copy.counts, expected=reason, exit=2,
                n1_own={'solved': n['solved'], 'solvable': n['solvable'], 'assigned': n['assigned']})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('training_public', type=Path)
    args = parser.parse_args()
    path = args.training_public
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
        for name in ('plan.json', 'manifest.json', 'complete.json'):
            (Path(tmp) / name).write_bytes((path / name).read_bytes())
        for name in ('inputs', 'assignments', 'trials', 'judge'):
            with gzip.open(Path(tmp) / (name + '.jsonl.gz'), 'wb') as f:
                f.write((path / (name + '.jsonl')).read_bytes())
        compressed = audit.Audit(Path(tmp)).run()
        audit.require(not compressed['errors'], 'gzip failed')
    normal = audit.Audit(path).run()
    audit.require(normal == compressed, 'uncompressed vs gzip')
    results = [test(path, change, reason) for change, reason in [
        ('remove success', 'missing trial'), ('duplicate success', 'unexpected or duplicate trial'),
        ('remove verdict', 'missing judge'), ('replace snapshot', 'record: trial substitution'),
        ('future observation', 'record: future/out-of-window event'), ('own prefix', 'own prefix mismatch'),
        ('shared prefix', 'record: shared prefix'), ('comparison', 'unequal common decision/measurement'),
        ('missing partner', 'missing assignment'), ('stale receipt', 'record: receipt'),
        ('missing elapsed', 'record: timing'), ('false refusal', 'record: judge verdict')]]
    arm = normal['histories']['own']['20']['arms']['N1']
    audit.require(results[0]['n1_own']['solved'] == arm['solved'] - 1
                  and results[0]['n1_own']['solvable'] == arm['solvable'], 'ITT failure')
    print(json.dumps(dict(gzip_identical=True, training_only=True, baseline_n1_own={
        'solved': arm['solved'], 'solvable': arm['solvable'], 'assigned': arm['assigned']},
        cases=results), indent=2))


if __name__ == '__main__':
    main()
