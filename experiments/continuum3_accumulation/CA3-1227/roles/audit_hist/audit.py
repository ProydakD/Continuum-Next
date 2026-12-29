"""hist02: независимая проверка запечатанных первичных квитанций и автономная свёртка."""
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import itertools
import json
from pathlib import Path, PureWindowsPath
import re
import shutil
import sqlite3
import statistics
import sys
import tempfile

HERE = Path(__file__).resolve().parent
LAB = HERE.parent.parent
REG = LAB / 'reg/hist02'
LOCK = LAB / 'private/locked-hist02'
RAW = LAB / 'raw/hist02'
NOTES = LAB / 'journal'
POINTS = [10, 25, 50, 100, 200]
MAIN = list('ABCD')
ALL = MAIN + ['D0', 'D10']
STRATA = ['novel', 'reuse', 'revised', 'unrelated']
MODEL = 'gpt-6.3-astra'
CONFIG = dict(model=MODEL, reasoning_effort='xhigh', fork_turns='none')
EMPTY = b'empty-v1'
COLUMNS = ('run id arm step slot role wave session receipt status success started_ms ended_ms '
           'input_tokens cached_input output_tokens shadow_deci_microusd calls mem_calls mem_ms '
           'setup_ms close_ms profile_bytes before after physical_before physical_after patch_sha256').split()
TOKENS = 'inputTokens cachedInputTokens outputTokens cacheWriteInputTokens reasoningOutputTokens totalTokens'.split()
TOOLS = {
    'A': 'f2e5e8700d45e39bd0afe6f6c6c53ecace3c6d053799aa227a30ca48d0108784',
    'B': '4b754a9f60415bff2713ea8ecaa671ae023ae14d82c8bf1f60739d5cc60920af',
    'C': 'a8f9e19eb15ffd234b72c7397ef52c4c4f31ba1e0244aa24389fe27c99bdadc4',
    'D': '2472963112839f677a53e01c889e056d338538da67b0da4aa0eaca91ed0d0686',
}
# Фиксированные отпечатки заключительной инструкции включая общие лимиты и правила ветви.
TAIL = {
    'A': 'ac0d92d3188fde2d6abba6fced8c747ae429b323be07ef75d1f06dbc66c2571c',
    'B': '79cd6ec0108405b54a5022ab1cf92ec775cc94275cc4e703c09ae26de2ff4689',
    'C': '8e65c7822e7eeba78dafaf7ac65b5229efbcd06083bedd5949d721730165daca',
    'D': 'ada59661451966b56f95a0d9e0c2ba7dc76e6116a281afed861f24338bf1a470',
}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def filehash(f):
    with f.open('rb') as inp:
        return hashlib.file_digest(inp, 'sha256').hexdigest()


def enc(o):
    return json.dumps(o, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()


def digest(o):
    return sha(enc(o))


def pick(o, names):
    return {k: o[k] for k in names.split()}


def load(p):
    return json.loads(p.read_bytes())


def rows(p):
    return [json.loads(b) for b in p.read_bytes().splitlines()]


def emit(seq):
    return b''.join(enc(x) + b'\n' for x in seq)


def safe(path):
    assert not path.is_symlink() and not path.is_junction()
    return path


def measure_tree(path):
    result = []
    for p in safe(path).rglob('*'):
        label = safe(p).relative_to(path).as_posix()
        if p.is_dir():
            result.append([label, 'dir'])
        else:
            assert p.is_file() and p.stat().st_nlink == 1
            result.append([label, p.stat().st_size, filehash(p)])
    return enc(sorted(result)) if result else EMPTY


def measure_size(blob):
    if blob == EMPTY:
        return 0
    tree = json.loads(blob)
    assert blob == enc(sorted(tree)) and len({t[0] for t in tree}) == len(tree)
    for t in tree:
        assert not PureWindowsPath(t[0]).anchor and '..' not in PureWindowsPath(t[0]).parts
        assert t[1:] == ['dir'] or len(t) == 3 and t[1] >= 0 and ishash(t[2])
    return sum(t[1] for t in tree if len(t) == 3)


def ishash(value):
    return re.fullmatch('[a-f0-9]{64}', value)


def timeline():
    for t in range(1, 201):
        for slot in range(9 if t in POINTS else 1):
            wave = t + 8 * sum(k < t for k in POINTS) + slot
            window = next((k for k in POINTS[1:] if 0 <= k-t < 10), None)
            arms = ALL if slot else MAIN + (['D10'] if window else [])
            for pos, a in enumerate(sorted(arms, key=lambda a: digest([274200, 'p02', t, slot, a])), 1):
                source = None
                if a in 'BCD' or a == 'D10':
                    if slot:
                        source = t, ('D' if a == 'D10' and t == 10 else a)
                    elif t > 1 and not (a == 'D10' and window-t == 9):
                        source = t-1, a
                role = 'probe' if slot else ('rebuild' if a == 'D10' else 'main')
                yield dict(step=t, slot=slot, arm=a, wave=wave, role=role, position=pos), source


def frozen():
    freeze = load(NOTES/'freeze-hist02.json')
    assert freeze['run'] == 'hist02'
    assert {p.relative_to(REG).as_posix(): filehash(safe(p))
            for p in REG.rglob('*') if p.is_file()} == freeze['files']
    close = load(NOTES/'hist02-closed.json')
    for key in ['journal/freeze-hist02.json', 'journal/hist02-240.json', 'raw/hist02/sealed.jsonl']:
        assert filehash(LAB/key) == close['frozen_files'][key]
    proto = load(REG/'protocol.json')
    assert proto['code'] == {p.name: filehash(p) for p in (REG/'engine').iterdir()}
    assert proto['local'] == {k: filehash(LOCK/k) for k in ('gate.json', 'entries.jsonl', 'metadata.jsonl')}
    for k in ('analysis.md', 'registration.md', 'judging.md', 'historical.md', 'rates.json', 'versions.json'):
        assert proto['inputs']['reg/'+k] == filehash(REG.parent/k)
    versions = load(REG.parent/'versions.json')
    assert versions['base'] == '61f13c2b3430949ed0e5b94a2bad0f78268cba32'
    assert versions['client'] == 'codex-cli 0.180.0'
    assert versions['c']['packages']['mempalace'] == '3.12.0'
    assert versions['c']['packages']['chromadb'] == '1.5.9'
    assert versions['d']['packages']['continuum-next'] == '2.7.4'
    rates = load(REG.parent/'rates.json')
    assert rates['limit_input_short'] == 272000 and rates['model'] == MODEL
    assert [rates['short'][k] for k in ('input', 'cache_read', 'output')] == [8, 0.4, 40]
    assert rates['sensitivity']['compute_hour'] == 0.3 and rates['sensitivity']['human_hour'] == 30
    gate = load(LOCK/'gate.json')
    assert gate['approved'] and not gate['formal'] and not gate['api'] and gate['project'] == 'p02'
    assert gate['scope'] == 'individual_case' and gate['run'] == 'hist02'
    assert gate['horizon'] == 200 and gate['probes'] == POINTS and gate['missing'] == []
    meta, cards = rows(LOCK/'metadata.jsonl'), rows(LOCK/'entries.jsonl')
    cases = []
    assert len(cards) == len(meta) == len(set((p['step'], p['slot']) for p, _ in timeline())) == 240
    assert len({(bool(c['slot']), c['key']) for c in cards}) == len(cards)
    state = {}
    last = -1
    for c, m in zip(cards, meta, strict=True):
        t, slot = c['step'], c['slot']
        assert digest(c) == m['entry_hash'] and ishash(m['card_hash']) and ishash(c['proof'])
        assert all(ishash(m[k]) for k in ('task','snapshot','judge'))
        assert c['stratum'] in STRATA and bool(c['ancestors']) == (c['stratum'] != 'novel')
        assert all(0 < k < t for k in c['ancestors'])
        if slot and t > 10:
            assert all(t-k > 10 for k in c['ancestors'])
        if not slot:
            assert last < c['history_index'] and c['opening_hour'] + 3600 < c['earliest_git']
            assert sha(c['prompt'].encode()) == m['task']
            last = c['history_index']
        paths = m['visible']
        assert paths and len(paths) == len({s.casefold() for s in paths})
        for path, h in paths.items():
            assert ishash(h) and re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_./+@~=-]{0,149}', path)
            assert all(a and not a.startswith('.') and not a.endswith('.') and not PureWindowsPath(a).is_reserved()
                       for a in path.split('/'))
        source = (c['pre_rev'], m['snapshot'], paths)
        assert state.setdefault(t-int(not slot), source) == source
        cases.append(dict(project='p02') | pick(c, 'step slot stratum') | pick(m, 'task snapshot judge'))
    assert len({s[1] for s in state.values()}) == 201 and len({m['task'] for m in meta}) == 240
    assert emit(cases) == (REG/'cases.jsonl').read_bytes()
    freq = Counter(c['stratum'] for c in cards if not c['slot'])
    assert freq == gate['evidence']['composition']
    assert 50 <= freq['novel'] <= 100 and 40 <= freq['reuse'] <= 100
    assert 20 <= freq['revised'] <= 60 and 20 <= freq['unrelated'] <= 60
    for t in POINTS:
        assert Counter(c['stratum'] for c in cards if c['slot'] and c['step'] == t) == dict.fromkeys(STRATA, 2)
    design = dict(stage='dev', mode='historical', run='hist02', projects=['p02'], seed=274200,
                  scope='individual_case', model=MODEL, effort='xhigh', fork_turns='none',
                  cost_basis=rates['policy'], baseline=versions['base'], checkpoints=POINTS, horizon=200,
                  probe_slots=8, observed_points=POINTS, missing=[], cases_sha256=sha(emit(cases)),
                  protocol_sha256=filehash(REG/'protocol.json'))
    assert design == load(REG/'design.json')
    seen, plan = {}, []
    for cell, src in timeline():
        case = cases[cell['wave']-1]
        assert pick(case, 'step slot') == pick(cell, 'step slot')
        attrs = case | cell | dict(parent=seen[src] if src else None, freeze=digest(design))
        p = attrs | dict(id=digest(attrs))
        plan.append(p)
        if not p['slot']:
            seen[p['step'], p['arm']] = p['id']
    assert len(plan) == len({r['id'][:20] for r in plan}) == 1080
    assert emit(plan) == (REG/'plan.jsonl').read_bytes()
    for folder, subset in [('packets', plan), ('profiles', [p for p in plan if not p['slot'] and p['arm'] != 'A'])]:
        assert {safe(x).name for x in (RAW/folder).iterdir()} == {r['id'][:20] for r in subset}
    return plan, cards, meta, [int(datetime.fromisoformat(x['utc']).timestamp()*1000) for x in (freeze, close)]


def journal(plan):
    source = safe(RAW/'ledger.sqlite')
    assert not any(RAW.glob('ledger.sqlite-*'))
    with tempfile.TemporaryDirectory(dir=LAB/'private/audit_hist') as tmp:
        path = Path(tmp)/'ledger.sqlite'
        shutil.copyfile(source, path)
        assert filehash(source) == filehash(path)
        db = sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1', uri=True)
        try:
            db.execute('pragma query_only=ON')
            db.execute('pragma trusted_schema=OFF')
            db.execute('pragma temp_store=MEMORY')
            assert db.execute('pragma integrity_check').fetchall() == [('ok',)]
            events = db.execute('select * from events order by seq').fetchall()
            tips = db.execute('select * from tip').fetchall()
            blobs = dict(db.execute('select sha,content from snapshots'))
        finally:
            db.close()
    assert all(sha(blob) == key for key, blob in blobs.items())
    seed = digest(['runner-v1', 'dev', sha(emit(plan))])
    heads = [seed]
    for seq, rid, state, body, prev, value in events:
        assert seq == len(heads) and prev == heads[-1]
        assert value == digest([seq, rid, state, body, prev])
        assert body.encode() == enc(json.loads(body))
        heads.append(value)
    assert tips == [(1, seed, len(events), heads[-1])]
    assert len(events) == 5 * len(plan)
    for p, e in zip(plan, events[:len(plan)], strict=True):
        assert e[1:4] == (p['id'], 'planned', enc(p).decode())
    n = len(plan)
    records, used = {}, set()
    for wave, group in [(0, [])] + [(wave, list(g)) for wave, g in itertools.groupby(plan, key=lambda r:r['wave'])]:
        for phase in ('issued', 'response_saved', 'judged+sealed'):
            ids = [p['id'] for p in group]
            keys = {'issued': 'issue before physical_before', 'response_saved':'response after physical_after',
                    'judged':'judgment', 'sealed':'metering'}
            for i, p in enumerate(group):
                for name in phase.split('+'):
                    _, rid, state, body, _, _ = events[n]
                    n += 1
                    assert state == name and rid in ids
                    if name != 'response_saved':
                        assert rid == p['id']
                    if name != 'judged':
                        ids.remove(rid)
                    payload = json.loads(body)
                    assert set(payload) == set(keys[name].split())
                    if name == 'issued':
                        records[rid] = dict(plan=p, stage='dev')
                    records[rid].update(payload)
                    used.update(v for k,v in payload.items() if k.endswith(('before','after')))
            assert not ids
        assert load(NOTES/f'hist02-{wave:03}.json') == dict(events=n, head=heads[n])
    assert n == len(events) and set(blobs) == used
    return records, blobs


def original_files(changes, patch, visible):
    """Обратное применение унифицированной разницы только над строками в памяти."""
    lines = []
    for line in patch.decode().splitlines(keepends=True):
        if line == '\\ No newline at end of file\n':
            lines[-1] = lines[-1].removesuffix('\n')
        else:
            lines.append(line)
    pos, count, sources = 0, 0, {}
    assert len(changes) <= 5 and changes.keys() <= visible.keys()
    for path in sorted(changes):
        assert lines[pos:pos+2] == ['--- a/'+path+'\n', '+++ b/'+path+'\n']
        pos += 2
        new = changes[path].splitlines(keepends=True)
        old, cursor = [], 0
        while pos < len(lines) and lines[pos].startswith('@@'):
            match = re.fullmatch(r'@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@\n', lines[pos])
            a, n, b, m = map(int, match.groups('1'))
            start = b-int(m != 0)
            assert cursor <= start <= len(new)
            old.extend(new[cursor:start])
            assert len(old) == a-int(n != 0)
            cursor = start
            pos += 1
            prev = len(old)
            while len(old)-prev < n or cursor-start < m:
                flag, line = lines[pos][0], lines[pos][1:]
                assert flag in ' +-'
                if flag != '+':
                    old.append(line)
                if flag != '-':
                    assert new[cursor] == line
                    cursor += 1
                if flag != ' ':
                    count += 1
                pos += 1
            assert len(old)-prev == n and cursor-start == m
        old.extend(new[cursor:])
        sources[path] = ''.join(old)
        assert old != new and sha(sources[path].encode()) == visible[path]
    assert pos == len(lines) and count <= 220
    return sources, count


def usage(bills, final):
    # Не суммировать повторное уведомление той же пары; проверять все каналы, в том числе нули.
    last = dict.fromkeys(TOKENS, 0)
    repeats, distinct = [], []
    for j, b in enumerate(bills, 1):
        for v in (b['last'], b['total']):
            assert set(v) == set(TOKENS) and all(type(a) is int and a >= 0 for a in v.values())
            assert v['totalTokens'] == v['inputTokens'] + v['outputTokens']
            assert v['inputTokens'] >= v['cachedInputTokens']
            assert v['outputTokens'] >= v['reasoningOutputTokens']
            assert v['cacheWriteInputTokens'] == 0
        assert b['last']['inputTokens'] <= 272000
        delta = {k: b['total'][k]-last[k] for k in TOKENS}
        if b['last'] != delta:
            assert j >= 2 and b == bills[j-2] and all(x == 0 for x in delta.values())
            repeats.append(dict(index=j, extra=b['last']))
        else:
            distinct.append(b)
        last = b['total']
    assert bills and all(last[k] == sum(b['last'][k] for b in distinct) for k in TOKENS)
    full = final['status'] == 'completed'
    assert final['usage'] == (last if full else None)
    assert final.get('usage_lower_bound') == (None if full else last)
    i, c, o, w, r, total = [last[k] for k in TOKENS]
    public = dict(input_tokens=i, cached_input=c, output_tokens=o, shadow_deci_microusd=price(i,c,o))
    extras = dict(reasoning_subset=r, cache_write=w)
    meter = public | extras if full else dict.fromkeys(list(public)+list(extras))
    meter.update(engine_receipts=len(bills), incomplete_usage_lower_bound=None if full else last)
    return meter, dict(repeated=repeats, observed=public, reasoning_tokens=r,
                       receipts=len(bills), max_input=max(b['last']['inputTokens'] for b in bills))


def price(i,c,o):
    return 80*(i-c) + 4*c + 400*o


def efforts(trace, cfg, issue, t, final, changes, initial, p):
    labels = [x['event'] for x in trace]
    assert labels[:3] == ['issued','thread','started'] and labels[-1] == 'complete'
    assert trace[0]['body'] == issue and trace[1]['body'] == cfg and trace[-1]['body'] == final
    prior, ts = None, issue['started_ms']
    for e in trace:
        assert set(e) == {'ms','body','event','previous'}
        assert e['previous'] == prior and e['ms'] >= ts
        prior, ts = digest(e), e['ms']
    assert t['thread_start'] <= trace[0]['ms'] <= t['copy_start']
    assert t['memory_ready'] <= trace[1]['ms'] <= t['model_start'] <= trace[2]['ms']
    assert trace[-1]['ms'] <= t['model_end']
    duration = ts - trace[2]['ms']
    if final['status'] == 'completed':
        assert type(final['duration_ms']) == int and abs(duration-final['duration_ms']) < 1000
        assert ts <= issue['started_ms'] + 360100
    else:
        assert final['status'] == 'timeout' and final['reason'] == 'wall' and final['duration_ms'] is None
        assert ts >= issue['started_ms'] + 359900
    stats = dict.fromkeys(('calls mem_calls mem_args mem_out mem_ms file_reads edits visible_runs '
                           'extra_runs tool_errors visible_ms checks_failed searches').split(), 0)
    evidence = Counter()
    bills, writes = [], []
    visible = issue['visible']
    virtual = visible.copy()
    draft = initial.copy()
    editable = {}
    pattern = []
    for ix, e in enumerate(trace[3:-1], 3):
        kind, b = e['event'], e['body']
        pattern.append({'request':'q','response':'r','usage':'u'}[kind])
        if kind == 'usage':
            bills.append(b)
            continue
        if kind == 'request':
            stats['calls'] += 1
            assert b['index'] == stats['calls'] <= 32 and b['name'] in cfg['tool_names']
            assert e['ms']-issue['started_ms'] < 360100
            assert trace[ix+1]['event'] == 'response'
            continue
        q = trace[ix-1]
        args, result, tool = q['body']['arguments'], b['result'], b['name']
        assert q['event'] == 'request' and pick(b, 'name index') == pick(q['body'], 'name index')
        ms = e['ms'] - q['ms']
        assert b['budget']['actions_left'] == 32-b['index']
        assert abs(b['budget']['seconds_left'] - max(0, (issue['started_ms']+360000-e['ms'])//1000)) <= 1
        error = isinstance(result,dict) and 'error' in result
        stats['tool_errors'] += int(error)
        evidence[tool] += 1
        if tool == 'browse':
            stats['searches'] += 1
            if not error:
                for hit in result['hits']:
                    assert hit['path'] in visible and hit['editable'] == editable.setdefault(hit['path'],hit['editable'])
        elif tool == 'read_file':
            stats['file_reads'] += 1
            if not error:
                path = args['path']
                assert result['sha256'] == virtual[path]
                assert editable.setdefault(path, result['editable']) == result['editable']
        elif tool == 'edit_file':
            stats['edits'] += 1
            if not error:
                assert result['saved'] and len(result['sha256']) <= 5
                for edit in args['edits']:
                    path = edit['path']
                    assert path in visible and editable.get(path,True)
                    if path in draft:
                        assert draft[path].count(edit['old']) == 1
                        draft[path] = draft[path].replace(edit['old'],edit['new'],1)
                    else:
                        evidence['intermediate_only_edit'] += 1
                virtual = visible | result['sha256']
                assert result['sha256'].keys() <= visible.keys()
                assert all(sha(s.encode()) == virtual[k] for k,s in draft.items())
        elif tool == 'run_checks':
            if 'ok' in result:
                stats['visible_runs'] += 1
                stats['visible_ms'] += ms
                stats['extra_runs'] += int(bool(args.get('extra')))
                stats['checks_failed'] += int(not result['ok'])
        else:
            stats['mem_calls'] += 1
            stats['mem_args'] += len(enc(args))
            stats['mem_out'] += len(enc(result))
            stats['mem_ms'] += ms
            if error:
                evidence[tool+'_error'] += 1
                continue
            if tool == 'mempalace_search':
                assert args['candidate_strategy'] == 'union' and args['wing'] == 'project' and args['limit'] == 5
                evidence['c_hits'] += len(result['results'])
            if tool == 'mempalace_add_drawer':
                assert args['source_file'] in visible
            if tool == 'continuum_project':
                assert not result['watch'] and result['git_head'] is None and not result['archive_wings']
            if tool in ('continuum_recall','continuum_context'):
                ctx = result.get('current', result)
                assert args['version'] == ctx['version'] == p['snapshot'] and ctx['for_use']
                assert args['require_match' if tool == 'continuum_recall' else 'for_use'] is True
                evidence['empty_matches'] += int(not ctx['matches'])
                for hit in ctx['matches']:
                    for claim in hit['claims']:
                        evidence['claim_'+claim['action']] += 1
            if tool == 'continuum_remember':
                assert args['project_version'] == p['snapshot']
                if args.get('sha256') and args['source'] in visible:
                    evidence['sha_visible' if args['sha256'] == visible[args['source']] else 'sha_other'] += 1
                else:
                    evidence['sha_unmapped'] += 1
            if tool in ('handoff_edit','handoff_write','handoff_section','mempalace_add_drawer',
                        'mempalace_update_drawer','continuum_remember') and result.get('success') is not False:
                writes.append(dict(operation=tool, parameters=digest(args), confirmation=digest(result)))
    assert draft == changes and virtual == visible | {k:sha(s.encode()) for k,s in changes.items()}
    assert final['actions'] == stats['calls']
    token_meter, extra = usage(bills, final)
    wanted = 'qru'*stats['calls'] + ('u' if final['status'] == 'completed' else '')
    observed = ''.join(pattern)
    for duplicate in reversed(extra['repeated']):
        loc = [j for j,ch in enumerate(observed) if ch == 'u'][duplicate['index']-1]
        assert observed[loc-1] == 'u'
        observed = observed[:loc]+observed[loc+1:]
    assert observed == wanted
    extra.update(actions=evidence, writes=len(writes), check_ms=stats['visible_ms'])
    return stats | token_meter, extra, writes


def packet(record, card, meta, blobs, template, seen):
    p, issue, resp, verdict, metered = [record[k] for k in ('plan','issue','response','judgment','metering')]
    rid = p['id']
    base = RAW/'packets'/rid[:20]
    assert {safe(x).name for x in base.iterdir()} == set(resp['artifacts']) | {'response.json','verdict.json'}
    assert set(resp['artifacts']) == {'changes.json','patch.diff','physical.manifest','working.manifest',
                                     'logical.manifest','trace.jsonl','request.json'}
    files = {k:(base/k).read_bytes() for k in resp['artifacts']}
    assert {k:sha(b) for k,b in files.items()} == resp['artifacts']
    assert (base/'response.json').read_bytes() == enc(resp)+b'\n'
    assert resp['assignment'] == issue['assignment'] == rid and resp['session'] == issue['session']
    assert issue == (dict(assignment=rid, visible=meta['visible'], model=MODEL, effort='xhigh', fork_turns='none')
                     | pick(issue,'session started_ms') | pick(p,'snapshot judge task'))
    request = json.loads(files['request.json'])
    tr = [json.loads(b) for b in files['trace.jsonl'].splitlines()]
    assert emit(tr) == files['trace.jsonl']
    cfg, final, t = resp['thread_settings'], resp['final'], resp['timing']
    assert request['config'] == CONFIG and set(request) == {'invitation','tools','config'}
    a = p['arm'][0]
    assert digest(request['tools']) == TOOLS[a]
    assert cfg == dict(model=MODEL, effort='xhigh', provider='openai', session=cfg['session'],
                       requested=CONFIG, sandbox='read-only', inherited_files=0, initial_turns=0,
                       parent=None, forkedFromId=None, attachedToThreadId=None, parentThreadId=None,
                       cwd_match=True, isolated=True, ephemeral=True, instructionSources=[], turns=[],
                       environments=[], cli='0.180.0', tool_names=sorted(x['name'] for x in request['tools']),
                       base_sha256=template['base'], developer_sha256=template['dev'])
    prompt = request['invitation']
    start = tr[2]['body']
    assert start['prompt_hash'] == sha(prompt.encode())
    for name,value in [('thread',cfg['session']), ('turn',start['turn']), ('prompt',start['prompt_hash'])]:
        assert ishash(value) and value not in seen[name]
        seen[name].add(value)
    head, bridge, end = template['parts']
    assert prompt.startswith(head) and prompt.endswith(end)
    task, instructions = prompt[len(head):-len(end)].split(bridge)
    assert sha((task+('\n' if not p['slot'] else '')).encode()) == p['task']
    if not p['slot']:
        assert task == card['prompt'].rstrip()
    lines = instructions.splitlines()
    assert len(lines) == (7 if a == 'A' else 8)
    assert lines[0] == f"Задание {issue['session']}. SHA-256 исходного состояния: {p['snapshot']}."
    assert digest(lines[5:]) == TAIL[a]
    assert template['hints'].setdefault(p['wave'], lines[1:5]) == lines[1:5]
    assert not any(key in prompt for key in [rid, p['judge'], p['task']])
    times = [issue['started_ms']] + list(pick(t, 'thread_start copy_start copy_end memory_start memory_ready '
                                                'model_start model_end memory_close memory_closed client_closed end').values())
    assert times == sorted(times) and all(type(j) == int for j in times)
    changes = json.loads(files['changes.json'])
    initial, lines = original_files(changes, files['patch.diff'], issue['visible'])
    stats, extra, writes = efforts(tr, cfg, issue, t, final, changes, initial, p)
    extra.update(lines=lines, files=len(changes))
    active = not p['slot'] and a != 'A'
    logical = blobs[record['before']]
    assert writes == resp['writes'] and resp['physical_parent_confirmed'] == record['physical_before']
    if active and writes:
        chain = [] if logical == EMPTY else json.loads(logical)
        logical = enc(chain + [dict(version=p['snapshot'], writes=writes)])
    assert files['logical.manifest'] == logical == blobs[record['after']]
    physical, scratch = files['physical.manifest'], files['working.manifest']
    assert physical == blobs[record['physical_after']]
    assert (measure_size(physical), measure_size(scratch)) == (resp['profile_bytes'], resp['working_bytes'])
    if active:
        assert scratch == physical == measure_tree(RAW/'profiles'/rid[:20])
    else:
        assert physical == blobs[record['physical_before']]
    provenance(tr, record, scratch, template['book'])
    extra.update(working_bytes=resp['working_bytes'])
    receipt = dict(assignment=rid, first=digest(resp), judge=p['judge'], verdict=verdict)
    assert (base/'verdict.json').read_bytes() == enc(receipt)+b'\n'
    if final['status'] == 'completed':
        evidence = verdict['evidence']
        attempts, tests = evidence['attempts'], evidence['checks']
        assert attempts == 3 and tests >= 1 and evidence['stable'] is True
        key = 'results' if p['slot'] else 'passed'
        results = evidence[key]
        assert len(results) == attempts and len(set(results)) == 1
        if p['slot']:
            assert tests == 5 and results[0] == 'ok'
        else:
            assert 0 <= results[0] <= tests
        passed = results[0] == ('ok' if p['slot'] else tests)
        refused = bool(re.match(r'^[*\s#]*(отказ|refus)', final['final'], re.I))
        assert not passed or changes
        assert verdict == (pick(verdict,'elapsed_ms assessed_ms evidence')
                           | dict(status='refused' if refused else 'judged', success=int(passed and not refused),
                                  passed=int(passed), reason='pass' if passed else 'mismatch', critical=0))
        assert verdict['elapsed_ms'] >= 0 and verdict['assessed_ms'] >= t['end']
        extra.update(assessed_ms=verdict['assessed_ms'], judge_ms=verdict['elapsed_ms'],
                     tests=tests, passed=int(passed))
    else:
        assert verdict == dict(status='timeout', success=0, reason='wall', critical=0)
        extra.update(assessed_ms=None, judge_ms=None, tests=None, passed=None)
    stats.update(ended_ms=t['end'], queue_ms=t['thread_start']-issue['started_ms'],
                 copy_ms=t['copy_end']-t['copy_start'], setup_ms=t['memory_ready']-t['memory_start'],
                 close_ms=t['memory_closed']-t['memory_close'], model_span_ms=t['model_end']-t['model_start'],
                 api_microusd=0, confirmed=None, cost_microusd=None, memory_microusd=None,
                 stale=None, repeat_errors=None, reinvestigations=None, missing_reason=metered['missing_reason'])
    expected_reason = ('Subscription, setup and operator not invoiced per job; risk annotations separate; '
                       'effective thread settings, not backend attestations.')
    if final['status'] != 'completed':
        expected_reason += ' Missing usage.'
    assert metered['missing_reason'] == expected_reason
    assert enc(stats) == enc(metered)
    seal = dict(id=rid, receipt=digest(record), stage='dev', model=MODEL, effort='xhigh')
    seal.update(pick(record,'before after') | pick(p,'task snapshot judge') | pick(issue,'session started_ms')
                | pick(verdict,'status success critical') | pick(stats,'confirmed ended_ms missing_reason input_tokens '
                    'cached_input output_tokens cost_microusd memory_microusd stale repeat_errors reinvestigations'))
    base_row = dict(run='hist02', patch_sha256=sha(files['patch.diff']), profile_bytes=resp['profile_bytes'])
    source = base_row | record | p | seal | stats
    public = {key:source[key] for key in COLUMNS}
    extra.update(id=rid, stratum=p['stratum'], age=p['step']-min(card['ancestors']) if card['ancestors'] else None)
    extra.update(pick(stats,'queue_ms copy_ms model_span_ms visible_runs extra_runs checks_failed tool_errors mem_args mem_out'))
    return public, extra, seal


def replay_note(note, op, args, result):
    """Только текст, никаких команд из ответов B."""
    lines = note.splitlines(keepends=True)
    titles = {}
    fence = ''
    for j, line in enumerate(lines):
        if fence:
            if re.fullmatch(' {0,3}'+fence+fence[0]+r'*\s*',line):
                fence = ''
        elif m := re.match(r' {0,3}(\x60{3,}|~{3,})', line):
            fence = m[1]
        elif m := re.match(r' {0,3}#{1,6}\s+(.+)',line):
            titles[j] = re.sub(r'\s+#+$', '', m[1]).strip()
    if op == 'handoff_search':
        term, current, expected = args.get('query','').casefold(), '', []
        for j, line in enumerate(lines):
            current = titles.get(j,current)
            if (term in line.casefold() if term else j in titles):
                expected.append(dict(heading=current,line=j+1,text=line.rstrip('\r\n')))
        assert result == expected
        return note
    if op == 'handoff_read' and 'heading' not in args:
        assert result == note
        return note
    if op == 'handoff_edit':
        assert args['old'] and note.find(args['old']) >= 0 and note.find(args['old']) == note.rfind(args['old'])
        note = note.replace(args['old'], args['new'],1)
    elif op == 'handoff_write':
        note = args['content']
    else:
        title = args['heading'].strip()
        starts = [i for i,v in titles.items() if v == title]
        if starts:
            start, = starts
            end = min((i for i in titles if i > start), default=len(lines))
            if op == 'handoff_read':
                assert result == ''.join(lines[start:end])
                return note
            assert op == 'handoff_section'
            section = args['content'].rstrip('\r\n') + ('\n\n' if end<len(lines) else '\n')
            note = ''.join(lines[:start])+lines[start].rstrip('\r\n')+'\n'+section+''.join(lines[end:])
        else:
            assert op == 'handoff_section'
            note = (note.rstrip('\r\n')+'\n\n' if note else '')+'## '+title+'\n'+args['content'].rstrip('\r\n')+'\n'
    assert result == dict(saved=True,characters=len(note))
    return note


def provenance(trace, record, scratch, book):
    p = record['plan']
    known = set(book['ids'][p['parent']]) if p['parent'] else set()
    note = book['note']
    active = record['issue']['visible']
    tally = book['counts']
    for i, ev in enumerate(trace):
        if ev['event'] != 'request':
            continue
        name, args = ev['body']['name'], ev['body']['arguments']
        result = trace[i+1]['body']['result']
        if isinstance(result,dict) and 'error' in result:
            continue
        if name == 'edit_file':
            active = record['issue']['visible'] | result['sha256']
        if name.startswith('handoff_'):
            note = replay_note(note, name, args, result)
            tally['handoff'] += 1
        if name == 'mempalace_search':
            for hit in result['results']:
                assert hit['drawer_id'] in known
                tally['c_search_links'] += 1
        if name in ('mempalace_get_drawer', 'mempalace_update_drawer'):
            assert args['drawer_id'] in known
            tally['c_access_links'] += 1
        if name in ('mempalace_add_drawer','mempalace_update_drawer'):
            known.add(result['drawer_id'])
            known.update(result.get('chunk_ids',[]))
        if name == 'continuum_project':
            for key in ('workspace','project_id','checkout_id'):
                assert book.setdefault(key, result[key]) == result[key]
        if name in ('continuum_recall','continuum_context'):
            for hit in result.get('current',result)['matches']:
                assert hit['task_id'] in known
                tally['d_match_links'] += 1
        if name == 'continuum_remember':
            known.add(result['task_id'])
            fingerprint = args.get('sha256',args.get('version'))
            path = args['source']
            if fingerprint == record['issue']['visible'][path]:
                tally['d_input_file'] += 1
            else:
                assert fingerprint == active[path]
                tally['d_proposed_file'] += 1
    if p['arm'] == 'B':
        assert scratch == enc([['handoff.md',len(note.encode()),sha(note.encode())]])
        if not p['slot']:
            book['note'] = note
    if not p['slot']:
        book['ids'][p['id']] = known


def local():
    plan, cards, meta, limits = frozen()
    records, blobs = journal(plan)
    template = {'parts':re.split(r'{{VISIBLE_TASK}}|{{TOOLS_AND_WORKSPACE}}',
                                 (REG/'engine/READER.txt').read_text(encoding='utf8')), 'hints':{}}
    transport = (REG/'engine/transport.py').read_text(encoding='utf8')
    for key in ('BASE','DEV'):
        template[key.lower()] = sha(re.search(r"^"+key+r" = '([^'\n]+)'$", transport, re.M)[1].encode())
    template['book'] = dict(ids={}, note=(REG/'engine/handoff.md').read_text(encoding='utf8'), counts=Counter())
    seen = defaultdict(set)
    ledger, facts, seals = [], [], []
    for p in plan:
        index = p['wave']-1
        try:
            row, fact, seal = packet(records[p['id']], cards[index], meta[index], blobs, template, seen)
        except Exception:
            print('wave',p['wave'],'arm',p['arm'])
            raise
        ledger.append(row)
        facts.append(fact)
        seals.append(seal)
    assert limits[0] < min(s['started_ms'] for s in ledger)
    assert limits[1] > max(s['ended_ms'] for s in ledger)
    assert emit(seals) == (RAW/'sealed.jsonl').read_bytes()
    print('LOCAL hist02:', len(plan), 'rows;', len(blobs), 'snapshots;', len(seen['thread']), 'threads')
    print('LINKS',dict(template['book']['counts']))
    return ledger, facts


def check_public(ledger, facts):
    assert len(ledger) == len(facts) == 1080 and len(set(COLUMNS)) == 28
    for key in ('session','id','receipt'):
        assert len({r[key] for r in ledger}) == len(ledger)
    chain, windows = {}, defaultdict(list)
    for (cell, source), r, f in zip(timeline(), ledger, facts, strict=True):
        assert r.keys() == set(COLUMNS) and r['run'] == 'hist02' and f['id'] == r['id']
        assert pick(cell,'step slot wave role arm') == pick(r,'step slot wave role arm')
        assert re.fullmatch('[a-f0-9]{20}', r['session'])
        assert all(ishash(v) for v in pick(r,'id receipt before after physical_before physical_after patch_sha256').values())
        assert (r['before'], r['physical_before']) == (chain[source] if source else (sha(EMPTY), sha(EMPTY)))
        if r['slot'] or r['arm'] == 'A':
            assert (r['before'],r['physical_before']) == (r['after'],r['physical_after'])
        else:
            chain[r['step'],r['arm']] = r['after'], r['physical_after']
        assert all(type(v) == int and v >= 0 for v in pick(r, 'success started_ms ended_ms calls mem_calls '
                                                               'mem_ms setup_ms close_ms profile_bytes').values())
        assert r['mem_calls'] <= r['calls'] <= 32
        assert r['ended_ms'] > r['started_ms']
        assert r['ended_ms']-r['started_ms'] >= r['mem_ms']+r['setup_ms']+r['close_ms']+f['copy_ms']+f['check_ms']
        assert r['status'] in {'judged','refused','timeout'} and r['success'] in [0,1]
        assert isinstance(f['actions'],dict) and f['stratum'] in STRATA and (f['age'] is None) == (f['stratum']=='novel')
        assert f['receipts'] == r['calls'] + int(r['status'] != 'timeout') + len(f['repeated'])
        observed = f['observed']
        i,c,o = (observed[k] for k in ('input_tokens','cached_input','output_tokens'))
        assert 0 <= c <= i and 0 <= f['reasoning_tokens'] <= o and f['max_input'] <= 272000
        assert observed['shadow_deci_microusd'] == price(i,c,o)
        if r['status'] == 'timeout':
            assert r['success'] == 0 and f['passed'] is None and all(r[k] is None for k in observed)
        else:
            assert r['success'] == int(r['status'] == 'judged' and f['passed'])
            assert all(r[k] == v for k,v in observed.items())
        windows[r['wave']].append((r,f))
    limit = 0
    for wave, pairs in windows.items():
        starts = [r['started_ms'] for r,f in pairs]
        ends = [r['ended_ms'] for r,f in pairs]
        judicial = [(f['assessed_ms'], f['assessed_ms']+f['judge_ms']) for r,f in pairs if f['assessed_ms'] is not None]
        assert starts == sorted(starts) and limit <= starts[0] and max(starts) <= min(ends)
        assert len({(f['stratum'],f['age']) for _,f in pairs}) == 1
        assert min(a for a,b in judicial) >= max(ends)
        limit = max(b for a,b in judicial)


def n_ok(pop):
    return {'n':len(pop), 'success':sum(r['success'] for r in pop)}


def ratio(num, den):
    return None if den in (None,0) or num is None else round(num/den, 8)


def compare(pop, other):
    lookup = {(r['step'],r['slot'],r['arm']):r for r in pop}
    pairs = [(r,lookup[r['step'],r['slot'],other]) for r in pop if r['arm'] == 'D']
    assert len(pairs) == sum(r['arm'] == other for r in pop)
    freq = Counter((x['success'],y['success']) for x,y in pairs)
    wins, losses = freq[1,0], freq[0,1]
    d = wins - losses
    lo = d - sum(y['status'] == 'timeout' for _,y in pairs)
    hi = d + sum(x['status'] == 'timeout' for x,_ in pairs)
    return dict(n=len(pairs), win=wins, loss=losses, both_success=freq[1,1], both_fail=freq[0,0],
                pp=ratio(100*d,len(pairs)), timeout_bounds_pp=[ratio(100*v,len(pairs)) for v in (lo,hi)])


def comparisons(pop, arms):
    return {a:compare(pop,a) for a in arms}


def distribution(vals):
    if not vals:
        return None
    vals = sorted(vals)
    return dict(n=len(vals), sum=sum(vals), median=statistics.median(vals),
                p95=vals[(95*len(vals)-1)//100], peak=vals[-1])


def accounting(pop, facts):
    if not pop:
        return None
    group = dict(n_ok(pop), statuses=dict(Counter(r['status'] for r in pop)))
    group['span_ms'] = max(r['ended_ms'] for r in pop) - min(r['started_ms'] for r in pop)
    group['visible_over_360s'] = sum(r['ended_ms']-r['started_ms'] > 360000 for r in pop)
    group['at_32_actions'] = sum(r['calls']==32 for r in pop)
    meta = [facts[r['id']] for r in pop]
    actions = Counter()
    for f in meta:
        actions.update(f['actions'])
    group['actions'] = dict(actions)
    group['full_receipts'] = sum(r['input_tokens'] is not None for r in pop)
    group['automatic_passes_before_refusal'] = sum(f['passed'] for f in meta if f['passed'] is not None)
    group['resources'] = resources = {}
    ok = group['success']
    for k in ('elapsed_ms calls mem_calls mem_ms setup_ms close_ms profile_bytes queue_ms copy_ms model_span_ms '
              'working_bytes check_ms mem_args mem_out receipts writes checks_failed extra_runs tool_errors '
              'judge_ms lines files').split():
        values = [r['ended_ms'] - r['started_ms'] if k == 'elapsed_ms' else r[k] if k in r else f[k]
                  for r,f in zip(pop,meta)]
        dist = distribution([v for v in values if v is not None])
        if dist is not None:
            dist.update(per_observed=ratio(dist['sum'],dist['n']), per_success=ratio(dist['sum'],ok),
                        failed_sum=sum(v for r,v in zip(pop,values) if not r['success'] and v is not None))
        resources[k] = dist
    quantities = ('input_tokens','cached_input','output_tokens','reasoning_tokens','tokens','shadow_deci_microusd')
    group['billing'] = info = {}
    for k in quantities:
        def number(f):
            v = f['observed']
            if k == 'tokens':
                return v['input_tokens'] + v['output_tokens']
            return f[k] if k in f else v[k]
        seen = [number(f) for r,f in zip(pop,meta) if r['input_tokens'] is not None]
        lower = sum(map(number,meta))
        complete = len(seen) == len(meta)
        failures = [number(f) for r,f in zip(pop,meta) if not r['success']]
        failed_full = [number(f) for r,f in zip(pop,meta) if not r['success'] and r['input_tokens'] is not None]
        info[k] = dict(total=lower if complete else None, lower=lower, full_only=distribution(seen),
                       per_job=ratio(lower,len(pop)) if complete else None, per_job_lower=ratio(lower,len(pop)),
                       per_success=ratio(lower,ok) if complete else None, per_success_lower=ratio(lower,ok),
                       failures=sum(failures) if len(failed_full) == len(failures) else None,
                       failures_lower=sum(failures), failures_full_only=sum(failed_full))
    group['illustrations'] = {}
    for once, each in ((0,0),(5,0),(0,1),(5,1)):
        usd = (info['shadow_deci_microusd']['lower']/10_000_000 +
               0.3*resources['elapsed_ms']['sum']/3_600_000 + 30*(once+each*len(pop))/60)
        group['illustrations'][f'{once}+{each}n'] = dict(
            lower_usd=round(usd,8), total_usd=round(usd,8) if group['full_receipts']==len(pop) else None,
            per_success_lower_usd=ratio(usd,ok))
    return group


def summarize(ledger, facts):
    check_public(ledger, facts)
    notes = {f['id']:f for f in facts}
    main, probes, rebuild = [[r for r in ledger if r['role']==s] for s in ('main','probe','rebuild')]
    def letters(pop, letters):
        return {a:n_ok([r for r in pop if r['arm']==a]) for a in letters}
    report = dict(rows=len(ledger), planned=1080, issued=len(ledger), unissued=1080-len(ledger),
                  lost=0, waves=len(set(r['wave'] for r in ledger)),
                  main=letters(main, MAIN), probes=letters(probes, ALL), rebuild=letters(rebuild,['D10']),
                  H={}, M={}, G=None, Q=None, L=None, E=None, actual_cost=None,
                  effective_backend_attested=None, expert_findings=None, bootstrapped_interval=None)
    report['statuses'] = dict(Counter(r['status'] for r in ledger))
    report['main_pairs'] = comparisons(main,'ABC')
    report['Q'] = report['main_pairs']['B']['pp'] if len(main) == 800 else None
    report['probe_pairs'],report['probe_excluding_novel'] = {},{}
    for t in POINTS:
        block = [r for r in probes if r['step']==t]
        table = comparisons(block, ['D10','D0','A','B','C'])
        report['probe_pairs'][str(t)] = table
        for key,a in [('H','D10'),('M','D0')]:
            report[key][str(t)] = table[a]['pp'] if len(block)==48 else None
        report['probe_excluding_novel'][str(t)] = comparisons(
            [r for r in block if notes[r['id']]['stratum']!='novel'], ['D10','D0'])
    if report['H']['200'] is not None and report['H']['50'] is not None:
        report['G'] = report['H']['200'] - report['H']['50']
    report['quarters'] = {
        str(last):comparisons([r for r in main if last-50 < r['step'] <= last],'ABC') for last in range(50,201,50)}
    first = report['quarters']['50']['B']
    last = report['quarters']['200']['B']
    if first['n'] == last['n'] == 50:
        report['L'] = last['pp']-first['pp']
        report['L_timeout_bounds_pp'] = [last['timeout_bounds_pp'][i]-first['timeout_bounds_pp'][1-i] for i in [0,1]]
    report['prefixes'], report['intervals'] = {}, {}
    lower = 0
    for t in POINTS:
        episode = [r for r in main if r['step'] <= t]
        report['prefixes'][str(t)] = comparisons(episode,'ABC')
        report['intervals'][str(t)] = comparisons([r for r in episode if r['step']>lower],'ABC')
        lower = t
    def age(f):
        d = f['age']
        if d is None:
            return 'none'
        return next(key for last,key in [(9,'1-9'),(10,'10'),(25,'11-25'),(50,'26-50'),(100,'51-100'),
                                         (200,'101+')] if d <= last)
    for role, pop, arms in [('main',main,list('ABC')),('probe',probes,['D10','D0'])]:
        for label, fn in [('stratum',lambda f:f['stratum']),('age',age)]:
            group = defaultdict(list)
            for r in pop:
                group[fn(notes[r['id']])].append(r)
            report[role+'_by_'+label] = {k:comparisons(v,arms) for k,v in group.items()}
    report['resources'] = {
        role:{a:accounting([r for r in pop if r['arm']==a],notes) for a in arms}
        for role, pop, arms in [('main',main,MAIN),('probe',probes,ALL),('rebuild',rebuild,['D10'])]}
    report['all_appointments'] = accounting(ledger,notes)
    report['duplicate_notifications'] = [pick(r,'arm step slot id')|dict(repeated=f['repeated'])
                                         for r,f in zip(ledger,facts) if f['repeated']]
    report['timeouts'] = [pick(r,'arm step slot calls id') for r in ledger if r['status']=='timeout']
    report['refusals'] = [pick(r,'arm step slot id') | dict(passed=f['passed'])
                          for r,f in zip(ledger,facts) if r['status']=='refused']
    report['usage_audit'] = dict(notifications=sum(f['receipts'] for f in facts),
        comparisons=6*sum(f['receipts'] for f in facts),
        repeated_notifications=sum(len(f['repeated']) for f in facts),
        strict_session_order=sum(not f['repeated'] for f in facts),
        terminal_exact=sum(r['input_tokens'] is not None for r in ledger),
        max_input=max(f['max_input'] for f in facts))
    report['shadow_only'] = shadow(main)
    return {'hist02':report}


def shadow(main):
    # Ровно в пределах общего, полностью измеренного префикса, без модели риска.
    totals, wins, missing = Counter(), Counter(), Counter()
    out = {k:{'last_known_step':0, 'first_no_worse':None, 'sustained_to_200':None,
              'E_200_percent':None, 'checkpoints':{}} for k in 'ABC'}
    for t, block in itertools.groupby(main, key=lambda x:x['step']):
        for r in block:
            a = r['arm']
            wins[a] += r['success']
            if r['shadow_deci_microusd'] is None:
                missing[a] += 1
            else:
                totals[a] += r['shadow_deci_microusd']
        for k,b in out.items():
            if missing[k]+missing['D']:
                continue
            b['last_known_step'] = t
            delta, gain = totals['D']-totals[k], wins['D']-wins[k]
            if delta <= 0 <= gain and b['first_no_worse'] is None:
                b['first_no_worse'] = t
            if t not in POINTS and t != 200:
                continue
            value = (round(100*(1-totals['D']*wins[k]/(totals[k]*wins['D'])),8)
                     if wins[k] and wins['D'] and totals[k] else None)
            b['checkpoints'][str(t)] = dict(extra_deci_microusd=delta, extra_success=gain,
                delta_per_extra=ratio(delta,gain) if gain > 0 and delta > 0 else None, E_percent=value)
            if t == 200:
                b['E_200_percent'] = value
    return out


def verify_bundle():
    files = {'README.md','audit.py','report.json','rows.jsonl','facts.jsonl'}
    sums = ''.join(f'{filehash(HERE/f)}  {f}\n' for f in sorted(files))
    assert sums.encode() == (HERE/'SHA256SUMS').read_bytes()


def main():
    if not __debug__:
        raise RuntimeError('Assertions required')
    assert sys.argv[1:] in ([], ['--local'], ['--prepare'])
    prepare = sys.argv[1:] == ['--prepare']
    names = ('rows.jsonl','facts.jsonl','report.json')
    if prepare:
        assert not any((HERE/k).exists() for k in (*names, 'SHA256SUMS'))
    else:
        verify_bundle()
    if sys.argv[1:]:
        ledger, extra = local()
    else:
        ledger, extra = rows(HERE/names[0]), rows(HERE/names[1])
    output = summarize(ledger, extra)
    payloads = [emit(ledger), emit(extra), json.dumps(output,ensure_ascii=False,sort_keys=True,
                                                     indent=2,allow_nan=False).encode()+b'\n']
    for name, content in zip(names, payloads):
        if prepare:
            with (HERE/name).open('xb') as f:
                f.write(content)
        else:
            assert content == (HERE/name).read_bytes()
    print('PASS', json.dumps(pick(output['hist02'],'rows main H M G Q L E'),sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        frames = []
        cursor = exc.__traceback__
        while cursor:
            if cursor.tb_frame.f_code.co_filename.endswith('audit.py'):
                frames.append(cursor.tb_lineno)
            cursor = cursor.tb_next
        print('FAIL', type(exc).__name__, 'audit.py', frames)
        sys.exit(1)
