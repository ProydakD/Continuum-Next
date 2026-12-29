"""Заново судит только сохранённую первую сдачу; без ledger-записей, хода модели и восстановления истории."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time

PACKAGE = Path(__file__).resolve().parents[1]


def check(value, why):
    if not value:
        raise ValueError(why)


def sha(body):
    return hashlib.sha256(body).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()


def filehash(path):
    return sha(path.read_bytes())


def first(run, prefix, local):
    check(re.fullmatch('[0-9a-f]{12,64}', prefix), 'use at least 12 hexadecimal characters of ID')
    check((local/'private').is_dir() and (local/'raw').is_dir(), 'need original lab, not a second archive')
    anchor = Path('journal') / ('freeze-' + run + '.json')
    check(filehash(local/anchor) == filehash(PACKAGE/anchor), 'wrong run identity')
    for name, value in read(PACKAGE/anchor)['files'].items():
        original = local/'reg'/run/name
        check(not original.is_symlink() and original.resolve().is_relative_to(local/'reg'/run), 'external source')
        check(filehash(original) == value and filehash(PACKAGE/'reg'/run/name) == value, 'different frozen source')
    table = PACKAGE/'export'/run/'primary.jsonl'
    check(filehash(table) == read(table.parent/'attestation.json')['prefix_sha256'], 'closed prefix changed')
    candidates = [r for r in map(json.loads, table.read_bytes().splitlines()) if r['id'].startswith(prefix)]
    check(len(candidates) == 1, 'ambiguous, unknown or not closed')
    record = candidates[0]
    rid = record['id']
    check(record['run'] == run and re.fullmatch('[0-9a-f]{64}', rid), 'record identity')
    packet = local/'raw'/run/'packets'/rid[:20]
    check(packet.resolve() == packet, 'aliased packet')
    check(record['source'] == packet.relative_to(local).as_posix(), 'foreign packet')
    response = read(packet/'response.json')
    check(response['assignment'] == rid and sha(canonical(response)) == record['response_sha256'], 'first response drift')
    check(response['artifacts'] == record['artifacts'], 'artifact set')
    for file, value in record['artifacts'].items():
        path = packet/file
        check(path.parent == packet and path.resolve() == path and filehash(path) == value, 'changed first artifact')
    return record, response


def project(verdict, saved):
    out = {k: verdict[k] for k in ('status', 'success', 'critical', 'refusal_control', 'passed') if k in verdict}
    if 'reports' in verdict:
        out['tests'] = {k: {'rc': v['rc'], 'timeout': v['timeout'], 'input_sha256': v['input_sha256'],
                            'log_ok': v['log_ok'] if saved else v['log'] == k + ' ok\n'}
                        for k, v in verdict['reports'].items()}
    if 'reason_sha' in verdict:
        out['reason_sha'] = verdict['reason_sha']
    elif 'reason' in verdict:
        out['reason_sha'] = sha(canonical(verdict['reason']))
    return out


def evaluate(run, local, prefix):
    start = time.monotonic_ns()
    record, response = first(run, prefix, local)
    os.chdir(local)
    engine = local/'reg'/run/'engine'
    sys.path.insert(0, str(engine))
    from dispatch import assess
    from plan import reopen, read_card
    design, plan = reopen(run)
    row, = [p for p in plan if p['id'] == record['id']]
    args = [local/'raw'/run, row, design['mode'], {'response': response}]
    if design['mode'] == 'historical':
        args.append(read_card(row['step'], row['slot']))
    verdict = assess(*args)
    left = project(record['judgment'], True)
    right = project(verdict, False)
    return dict(run=run, id=record['id'], step=row['step'], slot=row['slot'], arm=row['arm'],
                first=record['response_sha256'], patch=record['artifacts']['patch.diff'], judge=row['judge'],
                sealed=left, replayed=right, match=left == right,
                execution=('isolated_replay' if 'reports' in verdict or 'passed' in verdict
                           else 'status_only_no_completed_submission'),
                duration_ms=(time.monotonic_ns()-start)//10**6)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', choices=('cal1', 'ref1', 'dev1', 'hist02', 'hist05'))
    parser.add_argument('id', help='полный ID или уникальный префикс длиной от 12 символов')
    parser.add_argument('--local', type=Path, required=True, help='доверенная исходная лаборатория, Docker desktop-linux')
    options = parser.parse_args()
    check(sys.flags.isolated and sys.flags.dont_write_bytecode and sys.flags.utf8_mode, 'use -IB -X utf8')
    result = evaluate(options.run, options.local.resolve(), options.id)
    print(canonical(result).decode())
    if not result['match']:
        raise SystemExit(1)
