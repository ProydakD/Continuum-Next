"""Шесть состояний одного правила: общая база двух уточнений после раскрытия."""
from facts import check, digest, filehash, load, rows, sha, uniq

RUN = 'hist05'
ARMS = 'ABCD'
ORDER = 'SR' + ARMS
PROJECT = 'p05'


def controls(root, t, arm, card):
    variant = {'S': 'parent', 'R': 'reference'}[arm]
    path = root / 'evidence/witness-p05-bridge1' / f'{t:03}-{variant}.json'
    record = load(path)
    trial = record['trial']
    check(record['ok'] is True and trial == dict(id=card['key'], judge=card['judge'],
          step=t, variant=variant, edit=trial['edit']), 'ESLint: неверный контроль')
    mark = record['assessment']
    check(mark['success'] == int(arm == 'R'), 'ESLint: полярность контроля')
    return dict(arm=arm, edit=trial['edit'], link=None, receipt=filehash(path),
                accepted=mark['success'], evidence=mark['evidence'])


def submitted(arm, card, task, packet, row, proposal, result):
    rid = task['id']
    verdict = result['verdict']
    check(task['arm'] == arm and task['slot'] == 0 and task['step'] == card['step']
          and task['judge'] == result['judge'] == row['judge'] == card['judge']
          and task['task'] == card['task'] and task['role'] == 'main'
          and packet['completion']['status'] == 'completed'
          and verdict['status'] == packet['judgment']['status'] == 'judged'
          and verdict['success'] == row['success'] == packet['judgment']['success'],
          'ESLint: не сдана или утрачена связь с оценкой')
    link = dict(run=RUN, id=rid, changes=packet['artifacts']['changes.json'],
                proposal=packet['artifacts']['patch.diff'], response=packet['response_sha256'])
    return dict(arm=arm, edit=digest(proposal['touched']), link=link, receipt=digest(result),
                accepted=row['success'], evidence=verdict['evidence'])


def design(root):
    folder = root / 'export' / RUN
    read = lambda f: uniq(rows(folder / (f + '.jsonl')))
    plan = uniq(rows(root / 'reg' / RUN / 'plan.jsonl'))
    packets, records, sim = map(read, ('primary', 'sealed', 'similarity'))
    receipts = uniq(rows(folder / 'test-receipts.jsonl'), 'assignment')
    ids = {(r['step'],r['arm']): rid for rid,r in plan.items() if r['role'] == 'main'}
    cards = uniq([c for c in rows(folder / 'cards.jsonl') if c['slot'] == 0], 'step')
    suites = uniq(rows(root / 'roles/sensitivity_p05/suites.jsonl'), 'step')
    check(len(ids) == 800 and len(cards) == len(suites) == 200 and
          plan.keys() == records.keys() == packets.keys() == sim.keys() == receipts.keys(),
          'ESLint: неполный набор')
    items = []
    for t in range(1,201):
        card, suite = cards[t], suites[t]
        states = [controls(root, t, a, card) for a in 'SR']
        for arm in ARMS:
            rid = ids[t,arm]
            states.append(submitted(arm, card, plan[rid], packets[rid], records[rid],
                                    sim[rid], receipts[rid]))
        for state in states:
            proof = state['evidence']
            check(proof['complete'] and proof['vectors'] == 1
                  and proof['runs'] == suite['new'] and suite['old'] > 0
                  and int(proof['contract_passed'] == 1 and proof['failures'] == 0) == state['accepted'],
                  'ESLint: свёртка первичной проверки')
        passed = sum(s['accepted'] for s in states[2:])
        items.append(dict(step=t, key=card['key'], issue=card['issue'], url=card['origin_url'],
                          rule=card['source_files'][0].split('/')[-1][:-3], judge=card['judge'],
                          visible=card['visible'], old=suite['old'], new=suite['new'],
                          accepted=passed, states=states))
    return items


def local_changes(root, bridge, helper, item, state):
    """Только в исходной лаборатории. Не читает журнал пользовательской памяти."""
    from supplement import raw_edits
    key, arm = item['key'], state['arm']
    if arm in ARMS:
        return raw_edits(root, state['link'], state['edit'])
    changes = {} if arm == 'S' else helper.arm_edit(key, 'reference')
    check(digest({name:sha(content) for name,content in changes.items()}) == state['edit'],
          'ESLint: изменена правка опорного решения')
    return changes


def check_visible(bridge, item):
    previous = bridge.visible(item['key'])
    check(digest({k:sha(v) for k,v in previous.items()}) == item['visible'], 'ESLint: другой срез')
    return previous
