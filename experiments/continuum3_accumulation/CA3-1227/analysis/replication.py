"""Связь финальной поставки с отдельно проверенным кандидатом. Без получения новых ответов."""
import json
from facts import check, filehash, sha, data, uniq, load, parse, rows
import integrity
import rejudge


# Разрешённые изменения ограничены учётом последней роли, проверкой поставки и оценкой будущего опыта.
CHANGES = frozenset({
    'DECISIONS.json', 'REPORT.md', 'REPORT.html', 'RUN.md', 'analysis/conclusion.py',
    'agents.jsonl', 'journal/role-events.jsonl', 'recipe.json', 'derived.json', 'verify.py',
})
ADDITIONS = frozenset({
    'analysis/replication.py', 'analysis/next_measurement.py', 'tests/test_replication.py',
    'tests/test_next_measurement.py', 'measurements/next-sensitivity.json', 'evidence/after.json',
    'evidence/candidate01.manifest.txt', 'evidence/candidate01.unpack.json',
    'interpretation/replication.md', 'journal/ready-replication.json', 'journal/replication-closed.json',
    'journal/operations-finish.json', 'journal/next-projection.json',
    *('roles/replication/'+name for name in ('README.md','SHA256SUMS','recount.py','recount.json',
                                          'replay.jsonl','receipt.json')),
})


def index(path):
    entries = {}
    for line in path.read_text('utf8').splitlines():
        h, sep, k = line.partition('  ')
        check(sep and integrity.SHA_RE.fullmatch(h) and k not in entries, 'replication: manifest')
        entries[integrity.candidate(k)] = h
    return entries


def compare(before, after):
    dropped = before.keys() - after.keys()
    added = after.keys() - before.keys()
    changed = {k for k in before.keys() & after.keys() if before[k] != after[k]}
    check(not dropped and added <= ADDITIONS and changed <= CHANGES,
          'replication: unexpected differences '+str(sorted(dropped | (added-ADDITIONS) | (changed-CHANGES))[:6]))
    return dict(identical=len(before)-len(changed), added=len(added), changed=len(changed))


def unappend(root, before):
    # Обе ведомости ролей должны содержать в точности прежнюю последовательность + последнюю роль.
    for name,n in (('journal/role-events.jsonl',3), ('agents.jsonl',1)):
        lines = (root/name).read_bytes().splitlines(keepends=True)
        suffix = [parse(x) for x in lines[-n:]]
        check(len(suffix)==n and all(x['role']=='replication' for x in suffix) and
              sha(b''.join(lines[:-n]))==before[name], 'replication: role history '+name)
    rec = load(root/'recipe.json')
    check(rec['kind']=='delivery' and sha(data(dict(rec,kind='candidate'))+b'\n')==before['recipe.json'],
          'replication: cohorts')
    decision = load(root/'DECISIONS.json')
    check(decision['agents'].pop('replication')==1, 'replication: extra role')
    extra = decision['next_decision'].pop('sensitivity_screen')
    check(extra==load(root/'measurements/next-sensitivity.json') and extra['additional_issued']==0,
          'replication: planning is not an observation')
    # В исходной сериализации ключи целочисленных рубежей упорядочены как числа, не как строки.
    original = json.dumps(decision, ensure_ascii=False, allow_nan=False, separators=(',',':'))+'\n'
    check(sha(original.encode())==before['DECISIONS.json'], 'replication: prior decision changed')


def evidence_pair(expected, plan, primary, sealed, new):
    xid, side, accepted = expected
    check(new['run']==primary['run'] and new['id']==xid==primary['id']==sealed['id']==plan['id'],
          'replication: identity')
    check(plan['role']=='main' and new['arm']==plan['arm']==side and new['slot']==plan['slot']==0
          and new['step']==plan['step'] and new['judge']==plan['judge']==sealed['judge'],
          'replication: timeline')
    check(primary['receipt']==sealed['receipt'] and new['first']==primary['response_sha256']
          and new['patch']==primary['artifacts']['patch.diff'], 'replication: first submission')
    check(new['execution']=='isolated_replay' and new['duration_ms']>0 and
          new['sealed']==rejudge.project(primary['judgment'],True) and
          new['sealed']['status']==sealed['status']=='judged' and
          new['sealed']['success']==sealed['success']==accepted, 'replication: origin')
    check(new['match'] is (new['sealed']==new['replayed']), 'replication: inconsistent replay flag')
    return new['match']


def trials(root, records):
    pairs = rows(root/'measurements/replay.jsonl')
    check(len(pairs)==4 and {(x['run'],x['direction']) for x in pairs}==
          {(r,d) for r in ('hist02','hist05') for d in (-1,1)}, 'replication: missing sign')
    by_id = uniq(records)
    expected_ids = set()
    matched = 0
    for run in ('hist02','hist05'):
        def receive(name):
            return uniq(rows(root/'export'/run/(name+'.jsonl')))
        plans = uniq(rows(root/'reg'/run/'plan.jsonl'))
        primary = receive('primary')
        sealed = receive('sealed')
        for pair in pairs:
            if pair['run']!=run:
                continue
            check(pair['evaluable'] and pair['pair']=='D-B' and pair['ok'][0]-pair['ok'][1]==pair['direction'],
                  'replication: registered pair')
            for name,arm,ok in zip(('first','second'),('D','B'),pair['ok'],strict=True):
                key=pair[name]
                check(key in by_id and key not in expected_ids and pair['step']==plans[key]['step'],
                      'replication: missing or duplicate replay')
                expected_ids.add(key)
                matched += evidence_pair((key,arm,ok),plans[key],primary[key],sealed[key],by_id[key])
    check(expected_ids==set(by_id), 'replication: extra work')
    return matched


def continuity(root):
    receipt = load(root/'evidence/candidate01.unpack.json')
    old = root/'evidence/candidate01.manifest.txt'
    check(receipt['kind']=='candidate' and receipt['package']=='working-candidate01.zip'
          and receipt['clean_destination_new'] and receipt['verification']['exit']==0 and
          filehash(old)==receipt['manifest_sha256'], 'replication: prerequisite extraction')
    before = index(old)
    check(receipt['extracted']==len(before)+1, 'replication: candidate size')
    differences = compare(before, index(root/'SHA256SUMS'))
    unappend(root,before)
    return receipt, differences


def compare_recount(report, decision, census):
    checks = report['checks']
    check(checks['unique_assignments']==checks['unique_sessions']==2216
          and checks['common_start'] and checks['probe_states_preserved']
          and checks['points']==[10,25,50,100,200], 'replication: sessions')
    check(report['fresh02']['V']==report['fresh02']['n']==56 and census['fresh02_match'],
          'replication: terminal repetition')
    for run in ('hist02','hist05'):
        v = report[run]
        result = decision['unpooled_cases'][run]
        check(v['n']==1080 and all(v[k]==result[k] for k in ('G','Q','L'))
              and all(v[k]==[result[k][str(t)] for t in checks['points']] for k in ('H','M')),
              'replication: points '+run)
        check({a:x['V'] for a,x in v['costs'].items()}==result['accepted'] and
              v['unknown_price']==1080 and v['critical_unknown_on_accepted']==0,
              'replication: outcomes '+run)
        cmp = census['cases'][run]
        check(cmp['H_M_G_Q_L_match'] and cmp['paired_tables_match']==6
              and cmp['contract_sensitivity_match'], 'replication: paired outcomes')
        for other in 'ABC':
            ext = cmp['shadow_on_complete_pairs']['D-'+other]
            author = result['conditional_costs'][other]
            check((ext['pairs'],ext['D_V'],ext['other_V'])==
                  (author['n'],author['D_accepted'],author['other_accepted']) and
                  abs(ext['shadow_saving_pct']-author['conditional_percentage']['shadow'])<1e-8,
                  'replication: cost subset '+run+' '+other)


def confirm_role(root, candidate):
    import subprocess
    import sys
    folder = root/'roles/replication'
    check(integrity.sums(folder)==5, 'replication: role inventory')
    control = load(folder/'receipt.json')
    art, ver = control['artifact'], control['verify']
    check(control['status']=='pass_with_scope_limits' and ver['returncode']==0 and
          art['sha256']==candidate['sha256'] and art['archive']==candidate['package'] and
          art['bytes']==candidate['size_bytes'] and art['files']==candidate['extracted'] and
          art['uncompressed_bytes']==candidate['unpacked_bytes'] and
          ver['manifest_entries']+1==art['files'] and ver['manifest_passes']==2 and
          ver['regenerated_digest']==load_candidate_digest(candidate), 'replication: wrong candidate')
    receipt = control['recount']
    check(receipt['returncode']==0 and receipt['before_author_text'] and
          receipt['automatic_verify_status_visible'] and
          receipt['script_sha256']==filehash(folder/'recount.py') and
          receipt['stdout_sha256']==filehash(folder/'recount.json'), 'replication: recount provenance')
    p = subprocess.run([sys.executable,'-I','-B','-S','-X','utf8','recount.py',str(root)],
                       cwd=folder, stdin=subprocess.DEVNULL, capture_output=True, timeout=240)
    check(p.returncode==0 and not p.stderr and p.stdout==(folder/'recount.json').read_bytes(),
          'replication: independent recount does not reproduce')
    report = parse(p.stdout)
    decision = load(root/'DECISIONS.json')
    compare_recount(report,decision,control['comparison'])
    result = control['decision']
    check(result['conclusion']==decision['overall'] and result['field']==decision['field_status'] and
          result['action']==decision['owner_action'] and result['release'] is decision['release'] is False
          and not result['new_model_replication'] and not result['disagreements_on_checked_results'],
          'replication: reviewer decision differs')
    links = sum(report[k]['parent_links'] for k in ('hist02','hist05','fresh02'))
    check(links==receipt['parent_links'], 'replication: state continuity')
    replay = control['replay']
    records = rows(folder/'replay.jsonl')
    check(replay['model_calls']==0 and replay['sha256']==filehash(folder/'replay.jsonl')
          and replay['pairs']==4 and replay['isolated_replays']==len(records)==8,
          'replication: judge control')
    raw = uniq(replay['results'])
    for item in records:
        outcome = raw[item['id']]
        check(outcome['returncode']==0 and outcome['expected']==item['sealed']['success']
              and outcome['stdout_sha256']==sha(data(item)+b'\r\n'), 'replication: Windows stdout')
    matched = trials(root,records)
    check(matched==replay['matches']==8, 'replication: first judge changed')
    return dict(assignments=report['checks']['unique_assignments'], links=links, matched=matched)


def load_candidate_digest(candidate):
    line, = [s for s in candidate['verification']['output'] if s.startswith('PASS regenerated ')]
    return line.split('digest ',1)[1]


def verify(root):
    receipt, differences = continuity(root)
    return {**confirm_role(root,receipt), **differences}
