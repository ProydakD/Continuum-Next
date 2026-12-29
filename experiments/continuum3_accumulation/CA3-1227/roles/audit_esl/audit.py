"""Независимая арифметика hist05. Без импорта лаборатории, сетевых запросов и исполнения данных."""
import ast
from collections import Counter, defaultdict
from datetime import datetime
import difflib
from hashlib import sha256
import itertools
import json
from pathlib import Path, PureWindowsPath
import re
import sqlite3
import sys

HERE = Path(__file__).resolve().parent
LAB = HERE.parent.parent
REG = LAB / 'reg/hist05'
RAW = LAB / 'raw/hist05'
LOCK = LAB / 'private/locked-hist05'
JOURNAL = LAB / 'journal'
DB = LAB / 'private/audit_esl/ledger.sqlite'
RUN = 'hist05'
POINTS = [10, 25, 50, 100, 200]
FIELDS = ('run id arm step slot role wave session receipt status success started_ms ended_ms '
          'input_tokens cached_input output_tokens shadow_deci_microusd calls mem_calls mem_ms '
          'setup_ms close_ms profile_bytes before after physical_before physical_after patch_sha256').split()
CHANNELS = ('inputTokens cachedInputTokens outputTokens reasoningOutputTokens '
            'cacheWriteInputTokens totalTokens').split()
TOOLS = {
    'A': [],
    'B': 'handoff_read handoff_search handoff_edit handoff_section handoff_write'.split(),
    'C': 'mempalace_search mempalace_get_drawer mempalace_add_drawer mempalace_update_drawer'.split(),
    'D': 'continuum_project continuum_recall continuum_context continuum_remember continuum_task'.split()
}
BASIC = 'browse read_file edit_file run_checks'.split()
CONFIG = dict(model='gpt-6.3-astra', reasoning_effort='xhigh', fork_turns='none')
BASELINE = '61f13c2b3430949ed0e5b94a2bad0f78268cba32'
EMPTY = b'empty-v1'
NONE = sha256(EMPTY).hexdigest()
CLASS = ['reuse', 'revised', 'unrelated', 'novel']
VERSION = 'audit_esl/1.0'


def check(ok, label):
    if not ok:
        raise ValueError(label)


def unique(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs), 'duplicate key')
    return obj


def read(b):
    return json.loads(b, object_pairs_hook=unique)


def load(p):
    return read(p.read_bytes())


def lines(p):
    return [read(row) for row in p.read_bytes().splitlines()]


def raw(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()


def stream(items):
    return b''.join(raw(x) + b'\n' for x in items)


def sha(b):
    return sha256(b).hexdigest()


def h(x):
    return sha(raw(x))


def fh(p):
    md = sha256()
    with p.open('rb') as f:
        while chunk := f.read(1048576):
            md.update(chunk)
    return md.hexdigest()


def hashed(s, n=64):
    return type(s) is str and len(s) == n and re.fullmatch('[a-f0-9]+', s)


def take(obj, names):
    return {k: obj[k] for k in names.split()}


def same(a, b, label):
    check(raw(a) == raw(b), label)


def integer(x):
    return type(x) is int and x >= 0


def safe(p):
    check(not p.is_symlink() and not p.is_junction(), 'link')


def inventory(root, manifest=False):
    safe(root)
    tree = {}
    files = []
    for p in root.rglob('*'):
        safe(p)
        key = p.relative_to(root).as_posix()
        if p.is_dir():
            files.append([key, 'dir'])
        else:
            check(p.is_file(), 'special file')
            tree[key] = fh(p)
            if manifest:
                check(p.stat().st_nlink == 1, 'profile shares a file')
                files.append([key, p.stat().st_size, tree[key]])
    if manifest:
        return raw(sorted(files)) if files else EMPTY
    return tree


def coordinates():
    for t in range(1, 201):
        for slot in range(9 if t in POINTS else 1):
            arms = list('ABCD')
            if slot:
                arms.extend(['D0', 'D10'])
            elif any(0 <= k-t < 10 for k in POINTS[1:]):
                arms.append('D10')
            yield t, slot, sorted(arms, key=lambda a: h([274200, 'p05', t, slot, a]))


def calendar(cases, seed):
    heads = {}
    for w, ((t, s, arms), c) in enumerate(zip(coordinates(), cases, strict=True), 1):
        check((t, s) == (c['step'], c['slot']), 'coordinates')
        if not s and t in (16, 41, 91, 191):
            heads.pop('D10', None)
        for pos, arm in enumerate(arms, 1):
            branch = 'D' if (arm == 'D10' and s and t == 10) else arm
            role = 'probe' if s else 'rebuild' if arm == 'D10' else 'main'
            item = dict(c, wave=w, position=pos, arm=arm, role=role, parent=heads.get(branch), freeze=seed)
            item['id'] = h(item)
            if role != 'probe' and arm != 'A':
                heads[arm] = item['id']
            yield item


def registration():
    anchor_file = JOURNAL / 'freeze-hist05.json'
    anchor = load(anchor_file)
    check(anchor['run'] == RUN and inventory(REG) == anchor['files'], 'freeze')
    close = load(JOURNAL / 'hist05-closed.json')['frozen_files']
    for path in (anchor_file, JOURNAL/'hist05-240.json', RAW/'sealed.jsonl'):
        check(fh(path) == close[path.relative_to(LAB).as_posix()], 'closing hash')
    prot = load(REG/'protocol.json')
    check(inventory(REG/'engine') == prot['code'], 'engine')
    local = {n: fh(LOCK/n) for n in ('gate.json', 'entries.jsonl', 'metadata.jsonl')}
    same(prot['local'], local, 'locked cards')
    gate = load(LOCK/'gate.json')
    check(gate['approved'] is True and gate['formal'] is gate['api'] is False, 'admission')
    check(gate['project'] == 'p05' and gate['run'] == RUN and gate['scope'] == 'diagnostic', 'scope')
    check(gate['probes'] == POINTS and gate['horizon'] == 200 and gate['missing'], 'points')
    check(len(set(gate['sources'])) == gate['sources_count'] and set(gate['sources']) <= prot['inputs'].keys()
          and h(prot['inputs']) == gate['input_fingerprint'], 'catalog')
    public = ('registration.md', 'judging.md', 'historical.md', 'analysis.md', 'rates.json', 'versions.json')
    for n in public:
        check(fh(REG.parent/n) == prot['inputs']['reg/'+n], 'public protocol')
    versions = load(REG.parent/'versions.json')
    rates = load(REG.parent/'rates.json')
    check(versions['base'] == BASELINE and versions['client'] == 'codex-cli 0.180.0'
          and versions['d']['packages']['continuum-next'] == '2.7.4'
          and versions['c']['packages']['mempalace'] == '3.12.0'
          and versions['c']['packages']['chromadb'] == '1.5.9', 'frozen versions')
    check(rates['api_dispatch_enabled'] is False and rates['limit_input_short'] == 272000
          and rates['model'] == CONFIG['model'] and rates['sensitivity']['compute_hour'] == 0.3
          and rates['sensitivity']['human_hour'] == 30
          and take(rates['short'], 'input cache_read output') == dict(input=8, cache_read=0.4, output=40), 'tariff')
    design = load(REG/'design.json')
    expect = dict(run=RUN, stage='dev', scope='diagnostic', mode='historical', projects=['p05'], horizon=200,
                  model=CONFIG['model'], effort='xhigh', fork_turns='none', seed=274200, baseline=BASELINE,
                  checkpoints=POINTS, observed_points=POINTS, probe_slots=8, cost_basis=rates['policy'],
                  missing=gate['missing'], protocol_sha256=fh(REG/'protocol.json'), cases_sha256=fh(REG/'cases.jsonl'))
    same(design, expect, 'design')
    entries = lines(LOCK/'entries.jsonl')
    meta = lines(LOCK/'metadata.jsonl')
    main = {e['step']: e for e in entries if not e['slot']}
    cases, states = [], {}
    for (t, s, _), e, m in zip(coordinates(), entries, meta, strict=True):
        check(h(e) == m['entry_hash'] and hashed(m['card_hash']) and hashed(e['proof']), 'card')
        check(e['step'] == t and e['slot'] == s and e['stratum'] in CLASS, 'card order')
        check(hashed(e['pre_rev'], 40) and hashed(e['next_rev'], 40), 'revisions')
        labels = e['ancestors']
        check(all(integer(j) and 1 <= j < t for j in labels)
              and (e['stratum'] == 'novel') == (not labels), 'dependency')
        if s:
            check(not labels or t == 10 or min(labels) < t-10, 'recent probe')
            if t < 200:
                check(e['base_key'] == main[t+1]['key'] and e['pre_rev'] == main[t+1]['pre_rev'], 'probe base')
            else:
                check(e['pre_rev'] == main[t]['next_rev'], 'last probe base')
        else:
            check(sha(e['prompt'].encode()) == m['task'] and e['opening_hour']+3600 <= e['earliest_git'], 'prompt')
            check(t == 1 or e['history_index'] > main[t-1]['history_index'], 'history index')
        c = dict(project='p05', step=t, slot=s, stratum=e['stratum'], **take(m, 'snapshot task judge'))
        check(all(hashed(c[k]) for k in ('task', 'snapshot', 'judge')), 'coordinates hash')
        check(states.setdefault(t if s else t-1, c['snapshot']) == c['snapshot'], 'state at k')
        vis = m['visible']
        check(vis and len({n.casefold() for n in vis}) == len(vis), 'tree names')
        for n, val in vis.items():
            check(hashed(val) and re.fullmatch('[A-Za-z0-9_][A-Za-z0-9_./+@~=-]{0,149}', n)
                  and all(a and not a.startswith('.') and not a.endswith('.') and not PureWindowsPath(a).is_reserved()
                          and a.casefold() not in ('node_modules', '__pycache__', 'passwords', 'secrets')
                          for a in n.split('/')), 'visible path')
        cases.append(c)
    check(len(set(states.values())) == 201 and len({c['task'] for c in cases}) == 240
          and len({(bool(e['slot']), e['key']) for e in entries}) == 240, 'duplicate')
    for t in POINTS:
        check(Counter(c['stratum'] for c in cases if c['slot'] and c['step'] == t)
              == {k: 2 for k in CLASS}, 'balance')
    check(stream(cases) == (REG/'cases.jsonl').read_bytes(), 'case materialization')
    plan = list(calendar(cases, h(design)))
    check(stream(plan) == (REG/'plan.jsonl').read_bytes(), 'calendar')
    gaps = [main[t]['earliest_git']-main[t-1]['earliest_git'] for t in range(2, 201)]
    observations = dict(freeze_sha=fh(anchor_file), freeze_ms=int(datetime.fromisoformat(anchor['utc']).timestamp()*1000),
                        plan_sha=sha(stream(plan)), sealed_sha=fh(RAW/'sealed.jsonl'), design=h(design),
                        registered_inputs=len(prot['inputs']), checked_shared_inputs=len(public),
                        code_files=len(prot['code']), local_files=len(local),
                        earlier_git_decreases=sum(g < 0 for g in gaps), min_git_interval_s=min(gaps),
                        min_opening_margin_s=min(x['earliest_git']-x['opening_hour']-3600 for x in main.values()))
    return plan, entries, meta, observations


def replay(db, plan, info):
    db.execute('pragma query_only=ON')
    db.execute('pragma trusted_schema=OFF')
    check(db.execute('pragma integrity_check').fetchall() == [('ok',)], 'db integrity')
    check(db.execute('pragma query_only').fetchone() == (1,), 'query-only')
    seed = head = h(['runner-v1', 'dev', info['plan_sha']])
    it = iter(db.execute('select seq,id,state,body,previous,sha from events order by seq'))
    events = 0

    def event(kind, rid=None):
        nonlocal events, head
        n, key, state, body, prev, dig = next(it)
        events += 1
        check(n == events and kind == state and (rid is None or rid == key), 'event order')
        check(prev == head and dig == h([n, key, state, body, prev]), 'event hash')
        head = dig
        value = read(body)
        check(raw(value) == body.encode(), 'event encoding')
        return key, value

    def barrier(w):
        same(load(JOURNAL/f'hist05-{w:03}.json'), dict(events=events, head=head), 'anchor')

    records = {}
    for p in plan:
        same(event('planned', p['id'])[1], p, 'planned')
    barrier(0)
    for w, group in itertools.groupby(plan, key=lambda v: v['wave']):
        todo = []
        for p in group:
            rid = p['id']
            todo.append(rid)
            issue = event('issued', rid)[1]
            check(set(issue) == {'issue', 'before', 'physical_before'}, 'issue fields')
            records[rid] = dict(stage='dev', plan=p, **issue)
        open_ids = set(todo)
        while open_ids:
            rid, saved = event('response_saved')
            open_ids.remove(rid)
            check(set(saved) == {'response', 'after', 'physical_after'}, 'response fields')
            records[rid].update(saved)
        for rid in todo:
            for state, name in [('judged', 'judgment'), ('sealed', 'metering')]:
                part = event(state, rid)[1]
                check(list(part) == [name], 'fields')
                records[rid].update(part)
        barrier(w)
    check(next(it, None) is None and db.execute('select * from tip').fetchall() == [(1, seed, events, head)], 'tip')
    blobs = {k: v for k, v in db.execute('select sha,content from snapshots')}
    referenced = {v[k] for v in records.values() for k in ('before', 'after', 'physical_before', 'physical_after')}
    check(set(blobs) == referenced and all(sha(b) == k for k, b in blobs.items()), 'snapshots')
    info.update(events=events, head=head, anchors=241, snapshots=len(blobs), ledger_sha=fh(DB))
    return records, blobs


def instructions():
    # Только константы из синтаксического дерева. Ни импорт, ни вычисление выражений движка.
    def syntax(name):
        return ast.parse((REG/'engine'/name).read_text('utf8')).body

    def literal(nodes, key):
        node = next(x for x in nodes if isinstance(x, ast.Assign) and getattr(x.targets[0], 'id', '') == key)
        check(isinstance(node.value, ast.Constant), 'not a literal')
        return node.value.value

    tr = syntax('transport.py')
    ac = syntax('actions.py')
    reader = next(v for v in ac if getattr(v, 'name', '') == 'reader')
    parts = reader.body[0].value.values
    check(len(parts) == 15 and [literal(ac, n) for n in ('PATCH_FILES', 'PATCH_LINES', 'LIMIT', 'WALL')]
          == [5, 220, 32, 360], 'invitation limits')
    shared = literal(ac, 'COMMON_MEMORY')
    control = next(v for v in syntax('controls.py') if getattr(v, 'name', '') == '_tools')
    notes = [x.value.elts[0].value for x in ast.walk(control) if isinstance(x, ast.Return)]
    hints = dict(A=reader.body[1].value.orelse.value, B=notes[1], C=notes[2],
                 D=literal(syntax('dmemory.py'), '_HINT'))
    template = (REG/'engine/READER.txt').read_text('utf8')
    left, rest = template.split('{{VISIBLE_TASK}}')
    middle, right = rest.split('{{TOOLS_AND_WORKSPACE}}')
    cfg = dict(requested=CONFIG, model=CONFIG['model'], effort='xhigh', provider='openai', sandbox='read-only',
               instructionSources=[], inherited_files=0, initial_turns=0, turns=[], parent=None, environments=[],
               parentThreadId=None, attachedToThreadId=None, forkedFromId=None, cwd_match=True, isolated=True,
               ephemeral=True, cli='0.180.0', base_sha256=sha(literal(tr, 'BASE').encode()),
               developer_sha256=sha(literal(tr, 'DEV').encode()))
    schemas = {}

    def verify(p, issue, request, thread):
        a = p['arm'][0]
        names = BASIC + TOOLS[a]
        same(request['config'], CONFIG, 'requested model')
        check([t['name'] for t in request['tools']] == names, 'tools')
        for t in request['tools']:
            check(t['type'] == 'function' and schemas.setdefault(t['name'], h(t)) == h(t), 'tool schema')
        same(thread, dict(cfg, session=thread['session'], tool_names=sorted(names)), 'effective thread')
        prompt = request['invitation']
        task, commands = prompt[len(left):].rsplit(middle, 1)
        check(sha(task.encode()) == p['task'], 'invited task hash')
        hint = commands.splitlines()[1]
        check(sha(hint.encode()) == '0436552a50d5d8a45083870872f69c1470c44c70e051caa33d97588edf284f36',
              'project instructions')
        fields = iter([issue['session'], p['snapshot'], hint, '5', '220', '32', '360'])
        body = ''.join(v.value if isinstance(v, ast.Constant) else next(fields) for v in parts)
        check(prompt == left + task + middle + body + hints[a] + ('' if a == 'A' else '\n' + shared) + right,
              'template substitution')
        return sha(prompt.encode())
    return verify


def profile_size(b):
    if b == EMPTY:
        return 0
    files = read(b)
    check(files == sorted(files) and len({f[0] for f in files}) == len(files), 'physical inventory')
    for f in files:
        check(not PureWindowsPath(f[0]).drive and not f[0].startswith('/') and '..' not in f[0].split('/')
              and (f[1:] == ['dir'] or len(f) == 3 and integer(f[1]) and hashed(f[2])), 'profile entry')
    return sum(r[1] for r in files if len(r) == 3)


def patch_evidence(visible, changes, patch, saved, editable):
    check(set(changes) <= visible.keys() and len(changes) <= 5, 'scope')
    check(saved == {k: sha(v.encode()) for k, v in changes.items()}, 'saved edits')
    # Обратное наложение diff из сохранённых конечных байтов. Сходство с эталоном не проверяется.
    records = []
    for line in patch.decode().splitlines(True):
        if line == '\\ No newline at end of file\n':
            records[-1] = records[-1][:-1]
        else:
            records.append(line)
    pos = touched = 0
    regenerated = []
    for name in sorted(changes):
        check(records[pos:pos+2] == ['--- a/'+name+'\n', '+++ b/'+name+'\n'], 'diff headers')
        pos += 2
        after = changes[name].splitlines(True)
        before, cursor = [], 0
        while pos < len(records) and records[pos].startswith('@@'):
            match = re.fullmatch(r'@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@\n', records[pos])
            check(match, 'hunk')
            i, n, j, m = [int(x) if x else 1 for x in match.groups()]
            start = j - int(m > 0)
            before += after[cursor:start]
            check(len(before) == i - int(n > 0), 'hunk offset')
            old_len = len(before)
            cursor = start
            pos += 1
            while len(before)-old_len < n or cursor-start < m:
                op, value = records[pos][0], records[pos][1:]
                check(op in ' +-','diff sign')
                if op in ' +':
                    check(after[cursor] == value, 'diff payload')
                    cursor += 1
                if op in ' -':
                    before.append(value)
                touched += int(op != ' ')
                pos += 1
            check(len(before)-old_len == n and cursor-start == m, 'hunk counts')
        before += after[cursor:]
        check(sha(''.join(before).encode()) == visible[name], 'preimage')
        actual = list(difflib.unified_diff(before, after, 'a/'+name, 'b/'+name))
        check(actual, 'empty change')
        regenerated.extend(line if line.endswith('\n') else line+'\n\\ No newline at end of file\n' for line in actual)
    check(''.join(regenerated).encode() == patch, 'reconstructed patch')
    check(pos == len(records) and touched <= 220, 'diff scope')
    return {'changed_files': len(changes), 'changed_lines': touched,
            'editable_unseen': len(changes.keys()-editable)}


def unit_price(x):
    return 80*x['inputTokens'] - 76*x['cachedInputTokens'] + 400*x['outputTokens']


def tokens(receipts, final, markers):
    previous = dict.fromkeys(CHANNELS, 0)
    faults = []
    decisions = Counter()
    for i, bill in enumerate(receipts):
        last, total = bill['last'], bill['total']
        for values in (last, total):
            check(values.keys() == previous.keys() and all(integer(v) for v in values.values()), 'usage fields')
            check(values['totalTokens'] == values['inputTokens'] + values['outputTokens']
                  and values['cachedInputTokens'] <= values['inputTokens']
                  and values['reasoningOutputTokens'] <= values['outputTokens'], 'subsets')
        check(last['inputTokens'] <= 272000 and total['cacheWriteInputTokens'] == 0, 'tariff basis')
        delta = {k: total[k]-previous[k]-last[k] for k in CHANNELS if total[k]-previous[k] != last[k]}
        if delta:
            check(i and bill == receipts[i-1] and i == len(receipts)-1
                  and final['status'] == 'timeout', 'unresolved usage drift')
            faults.append(dict(index=i+1, previous=i, deviation=delta, repeated_body=h(bill)))
        elif i < len(markers):
            key = markers[i]
            decisions[key+'_receipts'] += 1
            decisions[key+'_tokens'] += last['totalTokens']
            decisions[key+'_shadow'] += unit_price(last)
        previous = total
    same(previous, final['usage'] or final['usage_lower_bound'], 'terminal usage')
    complete = final['usage'] is not None
    check(complete == (final['status'] == 'completed'), 'usage censoring')
    known = previous if complete else dict.fromkeys(CHANNELS)
    meter = dict(input_tokens=known['inputTokens'], cached_input=known['cachedInputTokens'],
                 output_tokens=known['outputTokens'], cache_write=known['cacheWriteInputTokens'],
                 reasoning_subset=known['reasoningOutputTokens'], engine_receipts=len(receipts),
                 shadow_deci_microusd=unit_price(previous) if complete else None,
                 incomplete_usage_lower_bound=None if complete else previous)
    return meter, dict(floor=previous, exceptions=faults, receipts=len(receipts),
                       decisions=dict(decisions) if complete and not faults else None)


def telemetry(events, rec, branch, counts):
    p, issue = rec['plan'], rec['issue']
    arms = TOOLS[p['arm'][0]]
    times = rec['response']['timing']
    final = rec['response']['final']
    window = ['thread_start','copy_start','copy_end','memory_start','memory_ready','model_start','model_end',
              'memory_close','memory_closed','client_closed','end']
    stamps = [issue['started_ms']] + [times[k] for k in window]
    check(set(times) == set(window) and all(integer(t) for t in stamps) and stamps == sorted(stamps), 'timestamps')
    check(stamps[1] <= events[0]['ms'] <= stamps[2] and stamps[5] <= events[1]['ms'] <= stamps[6]
          and stamps[6] <= events[2]['ms'] <= events[-1]['ms'] <= stamps[7], 'trace timestamps')
    prev = None
    clock = stamps[0]
    for e in events:
        check(e['previous'] == prev and e['ms'] >= clock and integer(e['ms']), 'trace chain')
        clock = e['ms']
        prev = h(e)
    same(events[0]['body'], issue, 'trace issue')
    same(events[1]['body'], rec['response']['thread_settings'], 'trace thread')
    same(events[-1]['body'], final, 'trace final')
    n = final['actions']
    check(integer(n) and n <= 32, 'action limit')
    kinds = [e['event'] for e in events]
    err = [e for e in events if e['event'] == 'engine_error']
    check(kinds == ['issued','thread','started'] + ['request','response','usage']*n + ['usage']
          + ['engine_error']*len(err) + ['complete'], 'alternation')
    meter = Counter({k:0 for k in ('calls mem_calls mem_args mem_out mem_ms file_reads edits visible_runs '
                                    'extra_runs tool_errors visible_ms checks_failed searches').split()})
    saved, editable, writes, results, markers = {}, set(), [], set(), []
    extra = Counter()
    known_ids = branch.copy()
    prior_lines = set()
    if p['arm'] == 'B' and p['parent']:
        text_file = RAW/'profiles'/p['parent'][:20]/'handoff.md'
        safe(text_file)
        prior_lines = set(text_file.read_text('utf8').splitlines())
    for j in range(n):
        q, a = events[3+3*j:5+3*j]
        req, reply = q['body'], a['body']
        name, args, res = req['name'], req['arguments'], reply['result']
        elapsed = a['ms']-q['ms']
        check(reply['name'] == name and req['index'] == reply['index'] == j+1
              and name in BASIC + arms and reply['budget']['actions_left'] == 31-j, 'tool pairing')
        check(integer(reply['budget']['seconds_left']) and reply['budget']['seconds_left'] <= 360, 'budget')
        error = isinstance(res, dict) and 'error' in res
        meter['calls'] += 1
        meter['tool_errors'] += int(error)
        markers.append('memory' if name in arms else 'other')
        if name in arms:
            meter.update(mem_calls=1, mem_ms=elapsed, mem_args=len(raw(args)), mem_out=len(raw(res)))
            extra[name] += 1
            if error or isinstance(res, dict) and res.get('success') is False:
                extra['memory_errors'] += 1
                continue
            write = (name in ('handoff_edit','handoff_section','handoff_write','mempalace_add_drawer',
                              'mempalace_update_drawer','continuum_remember')
                     or name == 'continuum_task' and 'arguments' in args and 'task' in res)
            if write:
                writes.append(dict(operation=name, parameters=h(args), confirmation=h(res)))
                extra['successful_writes'] += 1
            if name == 'handoff_search':
                extra['section_hits'] += len(res)
                extra['returned_earlier_lines'] += sum(
                    hit['text'] in prior_lines and len(hit['text'].strip()) >= 32
                    and not hit['text'].lstrip().startswith('#') for hit in res)
                extra['empty_section_searches'] += int(not res)
            if name == 'handoff_read':
                extra['reads_with_earlier_lines'] += int(any(
                    line in prior_lines and len(line.strip()) >= 32
                    and not line.lstrip().startswith('#') for line in res.splitlines()))
            if name == 'mempalace_search':
                check(args['candidate_strategy'] == 'union' and args['wing'] == 'project', 'search policy')
                extra['drawer_hits'] += len(res['results'])
                extra['empty_drawer_searches'] += int(not res['results'])
                for hit in res['results']:
                    key = hit['drawer_id']
                    results.add(key)
                    extra['earlier_drawer_hits'] += int(key in branch)
            if name == 'mempalace_get_drawer':
                check(args['drawer_id'] == res['drawer_id'], 'drawer id')
                extra['drawer_read_after_search'] += int(res['drawer_id'] in results)
                extra['earlier_drawer_read'] += int(res['drawer_id'] in branch)
            if name in ('mempalace_add_drawer','mempalace_update_drawer'):
                known_ids.add(res['drawer_id'])
            if name == 'continuum_project':
                check(res['watch'] is False and res['git_head'] is None, 'project')
            if name == 'continuum_remember':
                check(args.get('project_version', p['snapshot']) == p['snapshot'], 'record version')
                known_ids.add(res['task_id'])
            if name in ('continuum_recall','continuum_context'):
                ctx = res.get('current', res)
                check(args['version'] == ctx['version'] == p['snapshot'] and ctx['for_use'], 'context version')
                extra['empty_context'] += int(not ctx['matches'])
                for hit in ctx['matches']:
                    for claim in hit['claims']:
                        action = claim['action']
                        check(action in ('use','exclude','recheck'), 'action')
                        extra[action] += 1
                        extra['earlier_'+action] += int(hit['task_id'] in branch)
                        extra['unlinked_claims'] += int(hit['task_id'] not in known_ids)
        elif name == 'edit_file':
            meter['edits'] += 1
            if not error:
                check(res['saved'] and all(x['path'] in issue['visible'] for x in args['edits']), 'edit')
                saved = res['sha256']
        elif name == 'browse':
            meter['searches'] += 1
            if not error:
                for hit in res['hits']:
                    check(hit['path'] in issue['visible'], 'browse path')
                    if hit['editable']:
                        editable.add(hit['path'])
        elif name == 'read_file':
            meter['file_reads'] += 1
            if not error:
                path = args['path']
                check(path in issue['visible'] and res['sha256'] == saved.get(path, issue['visible'][path]), 'read')
                if res['editable']:
                    editable.add(path)
        elif name == 'run_checks' and 'ok' in res:
            meter.update(visible_runs=1, extra_runs=int(bool(args.get('extra'))),
                         checks_failed=int(not res['ok']), visible_ms=elapsed)
    same(writes, rec['response']['writes'], 'recorded updates')
    meter.update(setup_ms=stamps[5]-stamps[4], close_ms=stamps[9]-stamps[8], queue_ms=stamps[1]-stamps[0],
                 copy_ms=stamps[3]-stamps[2], model_span_ms=stamps[7]-stamps[6], ended_ms=stamps[-1])
    usage, detail = tokens([e['body'] for e in events if e['event'] == 'usage'], final, markers+['final'])
    result = dict(meter, **usage, confirmed=None, cost_microusd=None, memory_microusd=None,
                  repeat_errors=None, reinvestigations=None, stale=None, api_microusd=0)
    actual = rec['metering']
    check(bool(actual['missing_reason']), 'missing reason')
    result['missing_reason'] = actual['missing_reason']
    same(actual, result, 'meter drift')
    counts.update(detail, extra=dict(extra), trace_events=len(events), engine_errors=len(err),
                  will_retry=sum(e['body']['will_retry'] is True for e in err),
                  technical=take(result, 'queue_ms copy_ms model_span_ms tool_errors mem_args mem_out file_reads '
                                 'edits searches visible_ms visible_runs extra_runs checks_failed'))
    return saved, editable, known_ids


def judge(rec, packet, evidence, start, end):
    p, submitted, verdict = rec['plan'], rec['response'], rec['judgment']
    same(packet, dict(first=h(submitted), assignment=p['id'], judge=p['judge'], verdict=verdict), 'judge receipt')
    final = submitted['final']
    if final['status'] == 'timeout':
        check(final['reason'] == 'wall' and final['duration_ms'] is None and not final['final']
              and submitted['timing']['end']-rec['issue']['started_ms'] >= 360000, 'timeout')
        same(verdict, dict(status='timeout', success=0, critical=0, reason='wall'), 'censoring')
        return
    check(final['status'] == 'completed' and integer(final['duration_ms']), 'final status')
    check(verdict['assessed_ms'] >= start and integer(verdict['elapsed_ms'])
          and verdict['assessed_ms']+verdict['elapsed_ms'] <= end, 'judge timing')
    e = verdict['evidence']
    if p['slot']:
        check(e['judge'] == p['judge'] and hashed(e['digest']) and e['cases'] == len(e['observed']) > 0, 'probe evidence')
        passed = int(not e['failed'])
        reason = 'pass' if passed else 'fail'
        evidence.update(probe_checks=e['cases'], probe_observed=h(e['observed']), judge_digest=e['digest'])
    else:
        check(hashed(e['check_sha256']) and e['vectors'] == 1 and e['complete'] is True
              and 0 <= e['failures'] <= e['runs'] and e['runs'] > 0 and e['contract_passed'] in (0, 1),
              'work evidence')
        passed = int(e['contract_passed'] and not e['failures'])
        reason = 'accepted' if passed else 'behavior'
        evidence.update(runs=e['runs'], failures=e['failures'], contract=e['contract_passed'],
                        judge_digest=e['check_sha256'])
    refused = bool(re.search(r'^[*\s#]*(отказ|refus)', final['final'], re.I))
    check(not passed or evidence['changed_files'], 'empty accepted patch')
    same(take(verdict, 'passed status reason critical success'),
         dict(passed=passed, status='refused' if refused else 'judged', reason=reason, critical=0,
              success=int(passed and not refused)), 'automatic verdict')
    evidence['assessment_ms'] = verdict['elapsed_ms']


def extract():
    safe(RAW)
    source = RAW/'ledger.sqlite'
    check(HERE == LAB/'roles/audit_esl' and not (RAW/'ledger.sqlite-wal').exists(), 'require closed series')
    safe(source)
    safe(DB.parent)
    if not DB.exists():
        with source.open('rb') as src, DB.open('xb') as dst:
            while block := src.read(1048576):
                dst.write(block)
    safe(DB)
    check(fh(DB) == fh(source), 'require matching closed private copy')
    plan, entries, meta, info = registration()
    db = sqlite3.connect(DB.as_uri()+'?mode=ro', uri=True)
    try:
        records, blobs = replay(db, plan, info)
    finally:
        db.close()
    invite = instructions()
    sealed = lines(RAW/'sealed.jsonl')
    folders = {p['id'][:20] for p in plan}
    owners = {p['id'][:20] for p in plan if not p['slot'] and p['arm'] != 'A'}
    check(len(folders) == len(plan) and folders == {p.name for p in (RAW/'packets').iterdir()}, 'packets')
    check(owners == {p.name for p in (RAW/'profiles').iterdir()}, 'permanent profiles')
    starts, ends, histories = {}, {}, {}
    for rec in records.values():
        w = rec['plan']['wave']
        starts.setdefault(w, rec['issue']['started_ms'])
        ends[w] = max(ends.get(w, 0), rec['response']['timing']['end'])
    sessions, threads, turns, prompts = set(), set(), set(), set()
    rows, observations = [], []
    last = info['freeze_ms']
    keys = 'changes.json logical.manifest patch.diff physical.manifest request.json trace.jsonl working.manifest'.split()
    for p, export in zip(plan, sealed, strict=True):
        w, rid = p['wave'], p['id']
        rec = records[rid]
        issue, r, m, j = (rec[k] for k in ('issue','response','metering','judgment'))
        session = issue['session']
        obs = dict(id=rid, stratum=p['stratum'], ancestors=entries[w-1]['ancestors'],
                   task=p['task'], snapshot=p['snapshot'], judge=p['judge'])
        check(hashed(session, 20) and session not in sessions and issue['started_ms'] >= last
              and issue['started_ms'] >= ends.get(w-1, 0), 'issue sequence')
        sessions.add(session)
        last = issue['started_ms']
        same(issue, dict(assignment=rid, session=session, started_ms=last, model=CONFIG['model'], effort='xhigh',
                         fork_turns='none', visible=meta[w-1]['visible'], **take(p, 'task judge snapshot')), 'issue')
        parent = records.get(p['parent'])
        before, physical = (parent['after'], parent['physical_after']) if parent else (NONE, NONE)
        check((rec['before'], rec['physical_before']) == (before, physical) and r['physical_parent_confirmed'] == physical,
              'parent')
        base = RAW/'packets'/rid[:20]
        safe(base)
        check({f.name for f in base.iterdir()} == set(keys) | {'response.json','verdict.json'}, 'packet contents')
        packet = {}
        for key in keys + ['response.json','verdict.json']:
            safe(base/key)
            packet[key] = (base/key).read_bytes()
        same(read(packet['response.json']), r, 'first packet')
        same({k: sha(packet[k]) for k in keys}, r['artifacts'], 'artifacts')
        check(r['assignment'] == rid and r['session'] == session, 'response session')
        ev = [read(line) for line in packet['trace.jsonl'].splitlines()]
        check(stream(ev) == packet['trace.jsonl'], 'trace bytes')
        thread = r['thread_settings']
        prompt = invite(p, issue, read(packet['request.json']), thread)
        begun = ev[2]['body']
        check(begun['prompt_hash'] == prompt and hashed(begun['turn']) and hashed(thread['session'])
              and prompt not in prompts and thread['session'] not in threads and begun['turn'] not in turns, 'turn')
        prompts.add(prompt)
        turns.add(begun['turn'])
        threads.add(thread['session'])
        saved, editable, histories[rid] = telemetry(ev, rec, histories.get(p['parent'], set()), obs)
        obs.update(patch_evidence(issue['visible'], read(packet['changes.json']), packet['patch.diff'], saved, editable))
        persist = rid[:20] in owners
        logical = blobs[before]
        if persist and r['writes']:
            prior = [] if logical == EMPTY else read(logical)
            logical = raw(prior + [dict(version=p['snapshot'], writes=r['writes'])])
        working = packet['working.manifest']
        actual = inventory(RAW/'profiles'/rid[:20], manifest=True) if persist else blobs[physical]
        check(actual == blobs[rec['physical_after']] == packet['physical.manifest']
              and (not persist or actual == working)
              and logical == packet['logical.manifest'] == blobs[rec['after']], 'profile equality')
        check(profile_size(working) == r['working_bytes'] and profile_size(actual) == r['profile_bytes'], 'sizes')
        obs.update(working_bytes=r['working_bytes'], retained=persist, turn_reported_ms=r['final']['duration_ms'])
        judge(rec, read(packet['verdict.json']), obs, ends[w], starts.get(w+1, 10**15))
        info_fields = 'input_tokens cached_input output_tokens ended_ms'
        result = dict(id=rid, stage='dev', model=CONFIG['model'], effort='xhigh', session=session,
                      receipt=h(rec), started_ms=last, **take(rec, 'before after'), **take(p, 'judge snapshot task'),
                      **take(j, 'status success critical'), **take(m, info_fields+' confirmed missing_reason '
                              'cost_microusd memory_microusd reinvestigations repeat_errors stale'))
        same(export, result, 'sealed projection')
        row = dict(run=RUN, **take(p, 'id arm step slot role wave'), **take(result, 'session receipt status success started_ms'),
                   **take(m, info_fields+' shadow_deci_microusd calls mem_calls mem_ms setup_ms close_ms'),
                   **take(rec, 'before after physical_before physical_after'), profile_bytes=r['profile_bytes'],
                   patch_sha256=sha(packet['patch.diff']))
        rows.append(row)
        observations.append(obs)
    info.update(unique_threads=len(threads), unique_turns=len(turns), permanent_profiles=len(owners),
                packets=len(folders), distinct_prompts=len(prompts), unique_sessions=len(sessions))
    return {'rows.jsonl': stream(rows), 'evidence.jsonl': stream(observations), 'chain.json': raw(info)+b'\n'}


def validate(rows, details, chain):
    check(len(FIELDS) == 28 and len(rows) == len(details) == 1080, 'dimensions')
    samples = {}
    for r, e in zip(rows, details, strict=True):
        check(set(r) == set(FIELDS) and r['id'] == e['id'] and r['run'] == RUN, 'row schema')
        c = dict(project='p05', **take(r, 'step slot'), **take(e, 'task judge snapshot stratum'))
        check(samples.setdefault(r['wave'], c) == c, 'wave inputs')
    index = {}
    end = defaultdict(int)
    last = chain['freeze_ms']
    plan = list(calendar(samples.values(), chain['design']))
    check(sha(stream(plan)) == chain['plan_sha'], 'portable plan')
    for p, r, e in zip(plan, rows, details, strict=True):
        same(take(r, 'id arm step slot role wave'), take(p, 'id arm step slot role wave'), 'row order')
        check(all(hashed(r[k]) for k in ('id','receipt','before','after','physical_before','physical_after',
                                         'patch_sha256')) and hashed(r['session'], 20), 'hash')
        check(all(integer(r[k]) for k in ('step','slot','wave','success','started_ms','ended_ms','calls',
                                          'mem_calls','mem_ms','setup_ms','close_ms','profile_bytes')), 'integer')
        check(r['status'] in {'judged','refused','timeout','lost'} and r['success'] in (0,1)
              and (not r['success'] or r['status'] == 'judged'), 'outcome')
        check(max(last, end[r['wave']-1]) <= r['started_ms'] < r['ended_ms'], 'barrier')
        last = r['started_ms']
        end[r['wave']] = max(end[r['wave']], r['ended_ms'])
        check(r['mem_calls'] <= r['calls'] <= 32 and
              r['mem_ms']+r['setup_ms']+r['close_ms'] <= r['ended_ms']-last, 'resources')
        par = index.get(p['parent'])
        before = (par['after'], par['physical_after']) if par else (NONE,NONE)
        check((r['before'], r['physical_before']) == before, 'parent')
        if r['slot'] or r['arm'] == 'A':
            check((r['after'], r['physical_after']) == before
                  and r['profile_bytes'] == (par['profile_bytes'] if par else 0), 'immutable probe')
        index[r['id']] = r
        x = e['floor']
        check(x['inputTokens'] + x['outputTokens'] == x['totalTokens']
              and x['cachedInputTokens'] <= x['inputTokens'] and x['reasoningOutputTokens'] <= x['outputTokens']
              and x['cacheWriteInputTokens'] == 0, 'token count')
        expected = [x['inputTokens'],x['cachedInputTokens'],x['outputTokens'],unit_price(x)]
        if r['status'] in ('lost','timeout'):
            expected = [None]*4
        same([r[k] for k in FIELDS[13:17]], expected, 'shadow')
    for k in ('id','session','receipt'):
        check(len({r[k] for r in rows}) == len(rows), 'uniqueness')


def ratio(a, b):
    return round(a/b, 9) if b else None


def summary(xs):
    if not xs:
        return None
    ys = sorted(xs)
    n = len(ys)
    return dict(n=n, total=sum(ys), median=ys[(n-1)//2], p95=ys[(95*n-1)//100], peak=ys[-1])


def pct_difference(numerator, denominator):
    return ratio(100*numerator, denominator)


def floor_sum(rs):
    x = Counter()
    for r in rs:
        x.update(r['floor'])
    return dict(x, shadow_deci_microusd=unit_price(x))


def resources(rs):
    known = [r for r in rs if r['input_tokens'] is not None]
    successes = sum(r['success'] for r in rs)
    if not rs:
        return None
    partial = len(rs)-len(known)
    out = dict(n=len(rs), success=successes, complete=len(known), missing=partial,
               complete_sum=floor_sum(known) if known else None, lower=floor_sum(rs),
               actual_usage=None if partial else floor_sum(rs), status=dict(Counter(r['status'] for r in rs)),
               span_ms=max(r['ended_ms'] for r in rs)-min(r['started_ms'] for r in rs))
    attributes = ('elapsed_ms calls mem_calls mem_ms setup_ms close_ms profile_bytes working_bytes copy_ms '
                  'queue_ms model_span_ms edits visible_runs extra_runs visible_ms checks_failed file_reads '
                  'searches tool_errors mem_args mem_out tokens shadow_deci_microusd assessment_ms').split()
    out['distribution'] = {}
    for k in attributes:
        xs = [r[k] for r in rs if r.get(k) is not None]
        stats = summary(xs)
        if stats:
            stats['per_job'] = ratio(stats['total'], len(xs))
            stats['per_success'] = ratio(stats['total'], successes) if len(xs) == len(rs) else None
        out['distribution'][k] = stats
    if not partial:
        price = out['actual_usage']['shadow_deci_microusd']
        base = price/10**7 + .30*out['distribution']['elapsed_ms']['total']/3600000
        out['scenario_usd'] = dict(shadow=price/10**7, shadow_plus_compute=round(base, 8),
                                   plus_one_history_5m_and_each_1m=round(base+.50*(5+len(rs)), 8))
    return out


def pair(rs, arm, n=None):
    idx = {(r['step'],r['slot'],r['arm']): r for r in rs}
    coordinates = {(r['step'], r['slot']) for r in rs}
    totals = Counter()
    for t,s in coordinates:
        a, b = idx.get((t,s,'D')), idx.get((t,s,arm))
        if a is None or b is None:
            continue
        d, c = a['success'], b['success']
        totals['n'] += 1
        totals['D'] += d
        totals[arm] += c
        totals['win' if d>c else 'loss' if c>d else 'both_pass' if d else 'both_fail'] += 1
        totals['unknown_D'] += int(a['status'] in {'timeout','lost'})
        totals['unknown_other'] += int(b['status'] in {'timeout','lost'})
    n = len(coordinates) if n is None else n
    diff = totals['D']-totals[arm]
    missing = n-totals['n']
    return dict(n=totals['n'], target=n, D=totals['D'], other=totals[arm],
                win=totals['win'], loss=totals['loss'], both_pass=totals['both_pass'], both_fail=totals['both_fail'],
                pp=pct_difference(diff,n) if not missing else None,
                censoring_bounds_pp=[pct_difference(diff-totals['unknown_other']-missing, n),
                                     pct_difference(diff+totals['unknown_D']+missing, n)])


def controls(rs):
    return {arm: pair(rs, arm) for arm in 'ABC'}


def economics(rs, arm):
    groups = [[x for x in rs if x['arm'] == a] for a in ('D', arm)]
    if not all(len(g) and all(x['shadow_deci_microusd'] is not None for x in g) for g in groups):
        return None
    d, b = (sum(x['success'] for x in g) for g in groups)
    pd, pb = (sum(x['shadow_deci_microusd'] for x in g) for g in groups)
    td, tb = (sum(x['elapsed_ms'] for x in g) for g in groups)
    n = len(groups[0])

    def cost_delta(a, c):
        return pct_difference(d*c-b*a, d*c) if d and b else None

    shadow = cost_delta(pd, pb)
    return dict(n=n, pp=pct_difference(d-b, n), delta_shadow_deci_microusd=pd-pb, extra_successes=d-b,
                cost_per_success_shadow_pct=shadow, elapsed_scenario_pct=cost_delta(td,tb),
                compute_operator_scenarios_pct={f'{hist}m+{each}m': cost_delta(
                    3600*pd+3000*td+(hist+each*n)*18000000000,
                    3600*pb+3000*tb+(hist+each*n)*18000000000)
                    for hist in (0,5) for each in (0,1)},
                added_success_usd=ratio(pd-pb, 10**7*(d-b)) if d>b and pd>pb else None)


def aggregate(rows, details, chain):
    validate(rows, details, chain)
    work = []
    for r, e in zip(rows, details, strict=True):
        t = r['step']
        age = t-min(e['ancestors']) if e['ancestors'] else None
        label = 'none' if age is None else next(label for bound, label in
                [(9,'1-9'), (10,'10'), (25,'11-25'), (50,'26-50'), (100,'51-100'), (200,'101+')] if age <= bound)
        work.append(dict(r, **{k:v for k,v in e.items() if k != 'id'}, **e['technical'], age=label,
                         elapsed_ms=r['ended_ms']-r['started_ms'],
                         tokens=r['input_tokens']+r['output_tokens'] if r['input_tokens'] is not None else None))
    mains = [r for r in work if r['role']=='main']
    probes = [r for r in work if r['role']=='probe']
    out = dict(version=VERSION, scope='diagnostic', rows=len(rows), planned=1080, unissued=1080-len(rows),
               main={}, H={}, M={}, G=None, Q=None, L=None, E=None, actual_cost_usd=None,
               expert_outcomes=None, registration=chain, status=dict(Counter(r['status'] for r in work)),
               lost=sum(r['status']=='lost' for r in work), timeout=sum(r['status']=='timeout' for r in work))
    groups = defaultdict(list)
    for r in work:
        groups[r['role']+'/'+r['arm']].append(r)
    for a in 'ABCD':
        g = groups['main/'+a]
        out['main'][a] = dict(n=len(g), success=sum(r['success'] for r in g))
    out['main_strata'] = dict(Counter(r['stratum'] for r in mains if r['arm']=='D'))
    out['costs'] = {}
    for key, g in [('total',work), ('main',mains), ('probe',probes), *sorted(groups.items())]:
        related = Counter()
        decisions = Counter()
        for r in g:
            related.update(r['extra'])
            if r['decisions']:
                decisions.update(r['decisions'])
        if key.endswith(('/D','/D10','/D0')):
            for name in ('use','recheck','exclude','earlier_use','earlier_recheck','earlier_exclude'):
                related.setdefault(name,0)
        out['costs'][key] = dict(all=resources(g), failures=resources([r for r in g if not r['success']]),
                                 memory=dict(related), model_decisions_complete_only=dict(decisions))
    out['probes'] = {}
    for k in POINTS:
        g = [r for r in probes if r['step']==k]
        contrast = {a: pair(g, a, 8) for a in ('A','B','C','D10','D0')}
        out['H'][str(k)] = contrast['D10']['pp']
        out['M'][str(k)] = contrast['D0']['pp']
        out['probes'][str(k)] = dict(pairs=contrast,
            without_novel={a: pair([r for r in g if r['stratum'] != 'novel'],a,6) for a in ('D10','D0')},
            success={a: sum(r['success'] for r in g if r['arm']==a) for a in ('A','B','C','D','D0','D10')})
    if None not in [out['H']['200'],out['H']['50']]:
        out['G'] = out['H']['200']-out['H']['50']
    out['main_pairs'] = controls(mains)
    out['Q'] = pair(mains,'B',200)['pp']
    out['main_intervals'] = {str(start)+'-'+str(start+49):controls([r for r in mains if start<=r['step']<start+50])
                             for start in range(1,201,50)}
    first = out['main_intervals']['1-50']
    last = out['main_intervals']['151-200']
    if first['B']['n'] == last['B']['n'] == 50:
        out['late_minus_early_pp'] = {a:last[a]['pp']-first[a]['pp'] for a in 'ABC'}
        out['L'] = out['late_minus_early_pp']['B']
    out['prefixes'] = {str(k): {a:dict(pair=pair(g,a,k), scenario=economics(g,a)) for a in 'ABC'}
                       for k in POINTS for g in [[r for r in mains if r['step']<=k]]}
    for key, g, arms in [('main',mains,'ABC'), ('probe',probes,('D0','D10'))]:
        for dim in ['stratum','age']:
            labels = CLASS if dim=='stratum' else ('none','1-9','10','11-25','26-50','51-100','101+')
            out[key+'_by_'+dim] = {label:{a:pair([r for r in g if r[dim]==label], a) for a in arms}
                                   for label in labels}
    repeated = defaultdict(set)
    for r in work:
        if 'judge_digest' in r:
            repeated[r['wave'],r['patch_sha256']].add((r['judge_digest'],r['success']))
    out['observations'] = dict(
        distinct_judged_wave_patches=len(repeated),
        identical_patches_with_different_digest_or_result=sum(len(s)>1 for s in repeated.values()),
        technical_receipts=sum(r['receipts'] for r in work), usage_pairs=sum(r['receipts']*6 for r in work),
        receipt_drift=[dict(**take(r,'step slot wave arm receipts exceptions floor engine_errors will_retry'))
                       for r in work if r['exceptions'] or r['engine_errors']],
        trace_events=sum(r['trace_events'] for r in work), calls=sum(r['calls'] for r in work),
        changed_files_max=max(r['changed_files'] for r in work), changed_lines_max=max(r['changed_lines'] for r in work),
        changed_files_lacking_editable_hit=sum(r['editable_unseen'] for r in work),
        retained_profile_bytes=sum(r['profile_bytes'] for r in work if r['retained']),
        elapsed_over_budget_count=sum(r['elapsed_ms']>360000 for r in work),
        assessments=sum('assessment_ms' in r for r in work),
        contract_zero=sum(r.get('contract')==0 for r in work),
        work_checks=sum(r.get('runs',0) for r in work), work_check_failures=sum(r.get('failures',0) for r in work),
        probe_checks=sum(r.get('probe_checks',0) for r in probes),
        probe_waves_with_mixed_observed=sum(len({r['probe_observed'] for r in probes if r['wave']==w
                                                and 'probe_observed' in r})>1 for w in {r['wave'] for r in probes}),
        waves_with_multiple_evidence_digests=sum(len({r['judge_digest'] for r in work if r['wave']==w
                                                      and 'judge_digest' in r})>1 for w in range(1,241)))
    return {RUN:out}


def report(out):
    x = out[RUN]
    print(json.dumps({k:x[k] for k in ('rows','main','H','M','G','Q','L','E')}, ensure_ascii=False))
    return (json.dumps(out, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)+'\n').encode()


def verify_files():
    names = ['README.md','audit.py','chain.json','evidence.jsonl','report.json','rows.jsonl']
    expected = ''.join(f'{fh(HERE/name)}  {name}\n' for name in names).encode()
    check(expected == (HERE/'SHA256SUMS').read_bytes(), 'package checksums')


def main():
    args = sys.argv[1:]
    check(args in ([], ['--local']), 'usage: audit.py [--local]')
    verify_files()
    if args:
        for name, value in extract().items():
            check(value == (HERE/name).read_bytes(), 'different raw re-extraction: '+name)
        print('Local, closed ledger and raw packets: OK')
    out = aggregate(lines(HERE/'rows.jsonl'), lines(HERE/'evidence.jsonl'), load(HERE/'chain.json'))
    check(report(out) == (HERE/'report.json').read_bytes(), 'aggregate mismatch')
    print('Checksums, rows, schedule, aggregates: OK')


if __name__ == '__main__':
    main()
