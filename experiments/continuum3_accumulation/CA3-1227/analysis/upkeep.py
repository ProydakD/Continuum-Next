"""Механизм смены версии в реальном MCP: регламент reg/upkeep.md, профили только в work."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from math import ceil
from pathlib import Path
import re
import shutil
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lab'))
from common import check, data, digest, emit, durable, filehash, inventory, load, nbytes, physical, rows, save, sha
from dmemory import Memory

ENTRIES = ROOT / 'roles/depth/entries.jsonl'
CONDITIONS = 'local register / filed reports'
SCENES = ('same', 'other', 'verify', 'add', 'repeat')


def utc():
    return datetime.now(timezone.utc).isoformat()


def micros():
    return time.perf_counter_ns() // 1000


def cards():
    items = rows(ENTRIES)
    check([item['i'] for item in items] == list(range(1, 201)), 'bad order')
    return {item['i']: {key: item[key] for key in ('number', 'opened', 'title')} for item in items}


def filename(i):
    return f'issue-{i:03}.json'


def label(card):
    return f"Register {card['number']}: {card['opened']} · {card['title']}"


def version(items, build):
    source = {filename(i): sha(data(row) + b'\n') for i, row in items.items()}
    return digest({**source, 'build.txt': build})


def note(directory, items, i, version_id):
    path = directory / filename(i)
    body = path.read_bytes()
    item = load(path)
    check(item == items[i] and body == data(item) + b'\n', 'unexpected register entry')
    return dict(title='Report ' + str(item['number']), text=label(item),
                observation='Read ' + path.name + ' : ' + label(item), source=path.name,
                sha256=sha(body), conditions=CONDITIONS, project_version=version_id)


def calls(session, event, saved, note):
    method = session['scene']
    if method in ('seed', 'repeat'):
        result = event('continuum_remember', note)
        return {'created': result.get('created'), 'id': result.get('task_id'), 'rev': result.get('revision')}
    task_id, revision = saved['id'], saved['rev']

    def task(operation, **fields):
        nonlocal revision
        result = event('continuum_task', {
            'operation': 'continuum_' + operation,
            'arguments': {'task_id': task_id, 'expected_revision': revision, **fields}})
        if 'error' not in result:
            check(result['task']['revision'] == revision + 1 and result['task']['id'] == task_id, 'revision')
            revision += 1
        return result

    if 'error' in task('reopen_task', reason='New project snapshot', next_step='Read and compare'):
        return {'ok': False}
    if 'error' in task('claim_task'):
        return {'ok': False}
    if method == 'verify':
        result = task('verify_source', target='basis', conditions=CONDITIONS, reason='Same measured file',
                      sha256=note['sha256'])
        session['applicability'] = result.get('applicability')
        if 'error' in result:
            return {'ok': False}
        entries = []
    else:
        check(method == 'add', 'write in control')
        entries = [dict(kind='evidence', id='renewed', claim='note', stance='supports',
                        text=note['observation'], conditions=CONDITIONS, source=note['source'],
                        sha256=note['sha256'], project_version=note['project_version'])]
    result = task('checkpoint_task', result='Read from register', next_step='Keep for review',
                  entries=entries, release=True)
    return {'ok': 'error' not in result, 'status': result.get('task', {}).get('status'), 'rev': revision}


def read(event, task_id, version_id, expected):
    if not task_id:
        return {'action': 'no_id'}
    result = event('continuum_context', dict(task_id=task_id, version=version_id,
                                             conditions=CONDITIONS, for_use=True))
    if 'error' in result:
        return {'action': 'error'}
    packet = result.get('current', result)
    check(packet['for_use'] is True, 'not for use')
    matches = [item for item in packet['matches'] if item['task_id'] == task_id]
    if not matches:
        return {'action': 'not_found'}
    entry, = matches
    row, = entry['claims']
    check(row['action'] in ('use', 'recheck', 'exclude'), 'unknown action')
    check(row['usable'] == (row['action'] == 'use'), 'wrong use')
    if not row['usable']:
        check('text' not in row and all('text' not in e for e in row['evidence']), 'unexpected exposure')
    return dict(action=row['action'], state=row['state'], reasons=row['reasons'],
                body='text' in row, matches=row.get('text') == expected,
                body_sha256=sha(row['text'].encode()) if 'text' in row else None)


class Session:
    def __init__(self, directory, work, result, items):
        self.items = items
        self.directory = directory
        self.work = work
        self.result = result
        self.closed = {}

    def connect(self, scene, phase, version_id, predecessor=None):
        key = scene + '-' + phase
        profile = self.work / key
        start = micros()
        if predecessor:
            previous = self.work / predecessor
            check(sha(physical(previous)) == self.closed[predecessor], 'profile changed')
            shutil.copytree(previous, profile)
            check(sha(physical(profile)) == self.closed[predecessor], 'transfer changed profile')
        check(digest(inventory(self.directory)) == version_id, 'visible files')
        setup = micros()
        group = {'scene': scene, 'phase': phase, 'source': predecessor, 'start': utc(), 'version': version_id}
        with Memory('D', directory=self.directory, profile=profile, version=version_id,
                    python=ROOT / 'work/denv/Scripts/python.exe', weights=None, template=None) as m:
            ready = micros()
            identity = m.call('continuum_project', {})
            check('error' not in identity, 'project binding')
            stream = []
            for i, item in self.items.items():
                receipt = dict(i=i, scene=scene, phase=phase, events=[])

                def event(op, arguments):
                    before = micros()
                    reply = m.call(op, arguments)
                    elapsed = micros() - before
                    receipt['events'].append(dict(
                        op=arguments.get('operation', op), input=len(data(arguments)), output=len(data(reply)),
                        input_sha=digest(arguments), output_sha=digest(reply), us=elapsed, error='error' in reply))
                    return reply

                yield receipt, item, event
                stream.append(receipt)
            closing = micros()
        end = micros()
        check(m._proc.returncode == 0, 'exit code')
        check(digest(inventory(self.directory)) == version_id, 'visible changes')
        snapshot = physical(profile)
        self.closed[key] = sha(snapshot)
        group.update(end=utc(), transfer_and_inventory_us=setup-start, startup_us=ready-setup,
                     closing_us=end-closing, span_us=end-setup, bytes=nbytes(snapshot),
                     profile_sha256=sha(snapshot), parent_sha256=self.closed.get(predecessor))
        durable(self.result / f'{key}.jsonl', emit(stream))
        save(self.result / f'{key}.json', group)
        print(key, group['bytes'], round(group['span_us']/1e6, 3), 's', flush=True)

    def run(self):
        for i, card in self.items.items():
            durable(self.directory / filename(i), data(card)+b'\n')
        marker = self.directory / 'build.txt'
        durable(marker, b'1\n')
        first = version(self.items, sha(b'1\n'))
        second = version(self.items, sha(b'2\n'))
        initial = {}
        for receipt, _, event in self.connect('seed', 'write', first):
            i = receipt['i']
            measured = note(self.directory, self.items, i, first)
            receipt['source'] = measured['sha256']
            initial[i] = receipt['result'] = calls(receipt, event, None, measured)
        check(all(value['created'] and value['id'] for value in initial.values()), 'not seeded')
        check(len({value['id'] for value in initial.values()}) == 200, 'nondistinct')
        replacements = {}
        for scene in SCENES:
            if scene == 'other':
                durable(marker, b'2\n', replace=True)
            v = first if scene == 'same' else second
            source = 'seed-write'
            if scene in ('verify', 'add', 'repeat'):
                for receipt, _, event in self.connect(scene, 'write', v, source):
                    i = receipt['i']
                    measured = note(self.directory, self.items, i, v)
                    receipt['source'] = measured['sha256']
                    receipt['result'] = calls(receipt, event, initial[i], measured)
                    if scene == 'repeat':
                        replacements[i] = receipt['result']['id']
                source = scene + '-write'
            for receipt, card, event in self.connect(scene, 'read', v, source):
                i = receipt['i']
                receipt['old'] = read(event, initial[i]['id'], v, label(card))
                if scene == 'repeat':
                    receipt['returned'] = read(event, replacements[i], v, label(card))
        for key, fingerprint in self.closed.items():
            check(sha(physical(self.work/key)) == fingerprint, 'profile drift')
        save(self.result / 'profiles.json', self.closed)


def describe(items):
    return {'n': len(items), 'sum': sum(items), 'median': sorted(items)[ceil(.5*len(items))-1],
            'p95': sorted(items)[ceil(.95*len(items))-1]}


def audit(result, local=False):
    items = cards()
    profiles = load(result / 'profiles.json')
    expected = {'seed-write', *(scene+'-read' for scene in SCENES),
                'verify-write', 'add-write', 'repeat-write'}
    check(set(profiles) == expected, 'sessions')
    summary = {}
    original = {}
    replacements = {}
    for key in ('seed-write', 'same-read', 'other-read', 'verify-write', 'verify-read',
                'add-write', 'add-read', 'repeat-write', 'repeat-read'):
        scene, phase = key.split('-')
        first = scene in ('seed', 'same')
        v = version(items, sha(b'1\n' if first else b'2\n'))
        run = load(result / f'{key}.json')
        source = None if scene == 'seed' else ('seed-write' if phase == 'write' or scene in ('same','other')
                                             else scene+'-write')
        check((scene, phase, v, source, profiles.get(source), profiles[key]) ==
              tuple(run[p] for p in ('scene','phase','version','source','parent_sha256','profile_sha256')),
              'broken chain')
        if local:
            check(sha(physical(ROOT/'work/upkeep'/result.name/key)) == profiles[key], 'profile changed')
        log = rows(result / f'{key}.jsonl')
        check([r['i'] for r in log] == list(items), 'missing records')
        events = [e for r in log for e in r['events']]
        check(all(e['us'] >= 0 and min(e['input'],e['output']) > 0 and
                  all(re.fullmatch('[a-f0-9]{64}', e[field]) for field in ('input_sha','output_sha'))
                  for e in events), 'bad event')
        check(sum(e['us'] for e in events) + run['startup_us'] + run['closing_us'] <= run['span_us'],
              'inconsistent clock')
        table = dict(file_bytes=run['bytes'], span_us=run['span_us'], startup_us=run['startup_us'],
                     operations=Counter(e['op'] for e in events), errors=sum(e['error'] for e in events),
                     input_bytes=sum(e['input'] for e in events), output_bytes=sum(e['output'] for e in events),
                     call_us=describe([e['us'] for e in events]))
        for row in log:
            i = row['i']
            ops = [e['op'].removeprefix('continuum_') for e in row['events']]
            check(row['scene'] == scene and row['phase'] == phase, 'bad assignment')
            if phase == 'write':
                check(row['source'] == sha(data(items[i])+b'\n'), 'wrong basis')
                planned = {'seed': ['remember'], 'repeat': ['remember'],
                           'verify': ['reopen_task','claim_task','verify_source','checkpoint_task'],
                           'add': ['reopen_task','claim_task','checkpoint_task']}[scene]
                ok = not row['events'][-1]['error']
                check(ops == (planned if ok else planned[:len(ops)]) and not any(
                      e['error'] for e in row['events'][:-1]), 'operation order')
                if scene in ('seed','repeat'):
                    measured = dict(title='Report ' + str(items[i]['number']), text=label(items[i]),
                                    observation='Read ' + filename(i) + ' : ' + label(items[i]),
                                    source=filename(i), sha256=row['source'], conditions=CONDITIONS,
                                    project_version=v)
                    check(row['events'][0]['input_sha'] == digest(measured), 'bad registration')
                    (original if first else replacements)[i] = row['result']['id']
                else:
                    check(row['result']['ok'] == ok, 'wrong event result')
            else:
                ids = [('old', original[i])]
                if scene == 'repeat':
                    ids.append(('returned', replacements[i]))
                check(ops == ['context' for _, tid in ids if tid], 'missing read')
                for j, (field, task) in enumerate(ids):
                    part = row[field]
                    if not task:
                        check(part == {'action':'no_id'}, 'ghost read')
                        continue
                    check(row['events'][j]['input_sha'] == digest(dict(task_id=task, version=v,
                          conditions=CONDITIONS, for_use=True)), 'bad read target')
                    if part['action'] in ('not_found','error'):
                        continue
                    check(part['action'] in ('use','exclude','recheck'), 'action')
                    check(part['body'] == bool(part['body_sha256']) and (part['action']=='use' or
                          not part['body']), 'body flag')
                    check(part['matches'] == (part['body_sha256'] == sha(label(items[i]).encode())), 'claim')
        if phase == 'write':
            if scene in ('seed','repeat'):
                table['new'] = sum(r['result']['created'] is True for r in log)
                if scene == 'seed':
                    check(len(set(original.values())) == table['new'] == 200, 'missing seed')
                else:
                    table['new_distinct'] = len(set(replacements.values()) - set(original.values()) - {None})
            else:
                table['status'] = Counter(str(r['result'].get('status')) for r in log)
                if scene=='verify':
                    table['applicability'] = Counter(str(r.get('applicability')) for r in log)
        else:
            for field in (('old','returned') if scene=='repeat' else ('old',)):
                table[field] = dict(actions=Counter(r[field]['action'] for r in log),
                                    reasons=Counter(s for r in log for s in r[field].get('reasons', [])),
                                    matching=sum(r[field].get('matches', False) for r in log))
        summary[key] = table
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('trial', type=str)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--local', action='store_true')
    opts = parser.parse_args()
    check(re.fullmatch('[a-z][a-z0-9]{0,20}', opts.trial), 'trial label')
    result = ROOT / 'export/upkeep' / opts.trial
    if opts.execute:
        work = ROOT / 'work/upkeep' / opts.trial
        directory = work / 'register'
        directory.mkdir(parents=True)
        result.mkdir(parents=True)
        Session(directory, work, result, cards()).run()
        save(result / 'summary.json', audit(result, local=True))
    check(audit(result, local=opts.local) == load(result / 'summary.json'), 'summary drift')
    print('OK 9 sessions · 1,800 measurements')
