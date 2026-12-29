"""Регистрация входов и плана до запуска серии. Не запускает серверы."""
import hashlib
import json
import re
import sys
import time
from datetime import datetime, UTC
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1]
PRIVATE = LAB / 'private/depth'
sys.path.insert(0, str(LAB / 'lab'))
from common import POINTS, check, data, digest, durable, emit, filehash, load, rows, sha

FILES = ('requirements', 'opening_titles', 'deduplicated')
LOCAL = {f: LAB / f'private/corpus/p03/{f}.jsonl' for f in FILES}
REJECT = re.compile(r"""(?i)(?:\b(?:CVE|XSS|AES|SHA|hash|rsa|auth|ssh|ssl|tls|WAF|SQLi|ACL|JWT|API.?key|password|token|key|secrets?|private|credential|URL|admin|honeypot|rootkit|evasion|login|DoS|ECC|injection|shell|payload|exploit|hacks?|attack|session.cookie|malware)\b|vulnera|secur|sensitiv|cyber|protec|crypt|bypass|CWE|privileg|personal|mitm|signature|secret|certificat|https?://|/users?[/\\]|/home/|/tmp/|PermissionError|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|@[A-Za-z0-9_-]{2,}|[A-Fa-f0-9]{20,}|[^\x20-\x7e])""")
SKIP = {2579, 3973, 6352}  # Недостаточно конкретный заголовок.
SEED = 'intake200-v1'
CONDITION = 'active registry batch'
RELEASES = tuple(t for k in POINTS for t in (k-5, k))
ARMS = ('A', 'B', 'C', 'D', 'D0', 'D10')
SOURCE = 'registry.jsonl'
WEIGHTS = Path.home() / '.cache/chroma/onnx_models/all-MiniLM-L6-v2'
TEMPLATE = LAB / 'kit/templates/handoff.md'
PYTHONS = {arm: LAB / 'work' / (arm.lower() + 'env') / 'Scripts/python.exe' for arm in 'CD'}


def register():
    # Только открытые события. Ни тела issue, ни текст патча не читаются.
    requirements, titles, evidence = (rows(LOCAL[f]) for f in FILES)
    opened = {r['number']: r for r in titles}
    provenance = {r['id']: r for r in evidence}
    check(len(opened) == len(titles) and len(provenance) == len(evidence), 'source keys')
    check(len({r['number'] for r in requirements}) == len(requirements), 'duplicate pointer')
    selected = []
    for r in sorted(requirements, key=lambda a: (a['opened'], a['number'])):
        n = r['number']
        if REJECT.search(r['title']) or n in SKIP:
            continue
        d, t = provenance[r['id']], opened[n]
        ref, = d['requirement_refs']
        event = ref['opened']
        check(r['project'] == 'p03' and r['status'] == 'original_title_only_not_a_verified_spec'
              and r['url'] == ref['url'] == f'https://github.com/pytest-dev/pytest/issues/{n}'
              and n == ref['number'] == event['number'] and event['action'] == 'opened'
              and ref['event_precedes_change'] and d['event_before_earliest_git_timestamp']
              and event['created'] == r['opened'] < r['bound']
              and t['opening_title'] == r['title']
              and t['title_sha256'] == event['title_sha256'] == r['title_sha256']
              == sha(r['title'].encode('utf-8')), 'source mismatch ' + str(n))
        selected.append((n, r['opened'], r['title_sha256']))
    topics = (HERE / 'topics.txt').read_text('utf8').splitlines()
    check(len(topics) == 200 and len(selected) >= 200, 'sample size')
    entries = []
    for i, (line, (number, stamp, h)) in enumerate(zip(topics, selected), 1):
        n, room, title = line.split(' ', 2)
        check(int(n) == number and not REJECT.search(title) and sha(title.encode()) != h, 'curation ' + n)
        entries.append(dict(i=i, number=number, room=room, title=title,
                            opened=datetime.fromtimestamp(stamp, UTC).isoformat(), original_digest=h))
    check(len(set(r['title'] for r in entries)) == len({r['original_digest'] for r in entries}) == 200, 'distinct')
    return entries, dict(joined=len(requirements), excluded=len(requirements)-len(selected),
                         reserve=len(selected)-len(entries), selected=len(entries))


def registry(entries, release):
    prev = max((x for x in RELEASES if x < release), default=0)
    return emit(dict(pointer=pointer(e), opened=e['opened'], subject=e['title'],
                     batch='active' if e['i'] > prev else 'archived') for e in entries[:release])


def pointer(e):
    return 'PJQ' + str(e['number']).zfill(5)


def note(e, version):
    return f"{pointer(e)} | {e['title']} | registration {e['opened'][:10]} | active @ {SOURCE} sha256 {version}"


def build(entries):
    versions = {str(r): sha(registry(entries, r)) for r in RELEASES}
    qs = {}
    for line in (HERE / 'paraphrases.txt').read_text('utf8').splitlines():
        n, query = line.split(' ', 1)
        qs[int(n)] = query
    blocks = {}
    for k in POINTS:
        probes = []
        for i in [1, 2, k-5, k-4, k]:
            e = entries[i-1]
            rel = next(r for r in RELEASES if r >= i)
            title = note(e, versions[str(rel)]) + ' ' + e['room']
            phrase = qs[e['number']]
            tokens = lambda s: set(re.findall('[a-z0-9]+', s.lower()))
            check(not (tokens(title) & tokens(phrase)), 'query overlap ' + str(i))
            for kind, q in [('pointer', pointer(e)), ('paraphrase', phrase)]:
                probes.append(dict(i=i, kind=kind, query=q, active=rel==k))
        blocks[str(k)] = sorted(probes, key=lambda p: digest([SEED, k, p]))
    return dict(versions=versions, blocks=blocks)


def freeze():
    from controls import WEIGHTS as EXPECTED
    entries, counts = register()
    plan = build(entries)
    check({n: filehash(WEIGHTS / 'onnx' / n) for n in EXPECTED} == EXPECTED, 'weights')
    sources = {f: filehash(p) for f,p in LOCAL.items()}
    files = [HERE / name for name in ('topics.txt','paraphrases.txt','intake.py','measure.py','PLAN.ru.md')]
    files += [LAB / 'lab' / f for f in ('common.py', 'controls.py', 'dmemory.py')] + [TEMPLATE]
    files += [LAB/'reg/depth.md', *PYTHONS.values()]
    declared = {p.relative_to(LAB).as_posix():filehash(p) for p in files}
    out = dict(created_ns=time.time_ns(), files=declared, weights=EXPECTED, inputs=sources,
               counts=counts, entries=sha(emit(entries)), plan=digest(plan),
               python=sys.version.split()[0], seed=SEED)
    for name,value in [('entries.jsonl',emit(entries)), ('plan.json',data(plan)+b'\n'),
                       ('freeze.json',data(out)+b'\n')]:
        durable(HERE / name, value)
    print(counts, filehash(HERE/'freeze.json'))


def verify(inputs=True):
    frozen = load(HERE/'freeze.json')
    for f,h in frozen['files'].items():
        check(filehash(LAB / f) == h, 'changed resource: '+f)
    entries, plan = rows(HERE/'entries.jsonl'), load(HERE/'plan.json')
    check(sha(emit(entries)) == frozen['entries'] and digest(plan) == frozen['plan'], 'inputs')
    if inputs:
        check({f:filehash(p) for f,p in LOCAL.items()} == frozen['inputs'], 'corpus')
        check(register() == (entries, frozen['counts']) and plan == build(entries), 'selection')
    return entries, plan


if __name__ == '__main__':
    if sys.argv[1:] == ['--freeze']:
        freeze()
    elif sys.argv[1:] == ['--verify']:
        print('OK', len(verify()[0]))
    else:
        entries, counts = register()
        print(counts, digest(build(entries)))
