"""Различия двух версий тестового файла ESLint; первичная оценка не меняется."""
import argparse
from collections import Counter
from pathlib import Path
import re
import sys
if __name__ == '__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parent))
import esl_samples as samples
from facts import check, digest, emit, filehash, load, rows, sha

PLAN = 'suites-plan.jsonl'
TRIALS = 'suites-trials.jsonl'
CODES = ('count','message','message_id','begin','end','node','rule','fix',
         'suggestion','config','parse','assertion','other')
HASH = re.compile('[0-9a-f]{64}')


def jobs(items):
    for item in items:
        for version in (('old','new') if item['accepted'] < 4 else ('old',)):
            for state in item['states']:
                for attempt in (1,2):
                    yield item, state, version, attempt


def coords(item, state, version, attempt):
    return dict(step=item['step'], arm=state['arm'], version=version, attempt=attempt,
                source=digest(item), changes=state['edit'])


def known_hash(word):
    return type(word) is str and bool(HASH.fullmatch(word))


def validate(observation):
    """Проверка безопасности и внутренней согласованности, не качества ответа."""
    kind = observation.get('status')
    if kind in ('container','terminated','incomplete'):
        check(set(observation)=={'status'}, 'ESLint: неожиданный текст инфраструктуры')
        return
    check(kind == 'observed' and set(observation)==
          {'status','runs','failed','marks','first','vectors','passed','result'},
          'ESLint: неизвестный формат наблюдения')
    s = observation
    check(known_hash(s['result']) and all(type(s[k]) is int for k in ('runs','failed','vectors','passed'))
          and 0 <= s['passed'] <= s['vectors'] <= 1 and 0 <= s['failed'] <= s['runs'],
          'ESLint: неверные счётчики')
    check(isinstance(s['marks'],list) and len(s['marks']) == s['failed'],
          'ESLint: неполный перечень срабатываний')
    previous = 0
    for pos,code,proof in s['marks']:
        check(type(pos) is int and previous < pos <= s['runs'] and code in CODES and known_hash(proof),
              'ESLint: индикатор не из словаря или нарушен порядок')
        previous = pos
    check(s['first'] == (s['marks'][0][2] if s['marks'] else None), 'ESLint: первая причина')


def compatible(obs, item, state, version):
    validate(obs)
    if obs['status'] != 'observed':
        return obs['status']
    if obs['runs'] != item[version] or obs['vectors'] != int(version == 'new'):
        return 'coverage'
    if version == 'new':
        ev = state['evidence']
        if (ev['check_sha256'] != obs['result'] or ev['contract_passed'] != obs['passed']
                or ev['failures'] != obs['failed']):
            return 'receipt'
    return 'ok'


def validate_trial(record, item, state, version, attempt):
    given = coords(item,state,version,attempt)
    check(record.keys()==given.keys() | {'start_ms','ms','observation','assets'}
          and all(record[k] == v for k,v in given.items())
          and all(type(record[k]) is int and record[k] >= 0 for k in ('start_ms','ms'))
          and known_hash(record['assets']), 'ESLint: подмена координат')
    return compatible(record['observation'], item, state, version)


def resolve(pair, item, state, version):
    check(len(pair) == 2, 'ESLint: нет повтора')
    status = [validate_trial(r,item,state,version,a) for a,r in enumerate(pair,1)]
    if status != ['ok','ok']:
        return next(v for v in status if v != 'ok'), None
    if pair[0]['assets'] != pair[1]['assets'] or pair[0]['observation'] != pair[1]['observation']:
        return 'unstable', None
    return 'ok', pair[0]['observation']


def assess(items, trials):
    check(len(trials)==sum(1 for _ in jobs(items)), 'ESLint: число повторов')
    pairs = iter(trials)
    verdicts,groups,steps = Counter(), Counter(), []
    errors = {'old':Counter(), 'new':Counter()}
    levels = {v:Counter() for v in errors}
    failures = {v:Counter() for v in errors}
    old_counts = {a:Counter() for a in samples.ARMS}
    controls,skips,impacts,reviewed = Counter(),[],[],[]
    for item in items:
        t = item['step']
        state_list = item['states']
        check(''.join(s['arm'] for s in state_list)==samples.ORDER, 'ESLint: порядок состояний')
        groups[item['accepted']] += 1
        obs = {}
        for v in (('old','new') if item['accepted'] < 4 else ('old',)):
            for state in state_list:
                arm = state['arm']
                flag, mark = resolve([next(pairs),next(pairs)],item,state,v)
                verdicts[flag] += 1
                obs[v,arm] = mark
                if mark is None:
                    skips.append([t,arm,v,flag])
                elif arm in samples.ARMS:
                    codes = [tag[1] for tag in mark['marks']]
                    errors[v].update(codes)               # первые признаки по тестам
                    levels[v].update(set(codes))          # по сдачам, возможно несколько
                    if codes:
                        failures[v][codes[0]] += 1       # только первый на сдачу
        mask = ''.join('?' if obs['old',arm] is None else
                       ('-' if obs['old',arm]['failed'] else '+') for arm in 'SR')
        controls[mask] += 1
        split = 0 < item['accepted'] < 4
        step = dict(step=t,issue=item['issue'],controls=mask,arms={})
        for state in state_list[2:]:
            a = state['arm']
            s = state['evidence']
            label = (('suite' if s['failures']==0 else 'suite_fail') +
                     ('+vector' if s['contract_passed'] else '+vector_fail'))
            old = obs['old',a]
            new = obs.get(('new',a))
            tag = None if old is None else bool(old['failed'])
            kind = ('not_comparable' if mask!='++' else 'unknown' if tag is None
                    else 'lost' if tag else 'passed')
            accepted = 'accepted' if state['accepted'] else 'rejected'
            old_counts[a][label] += 1
            old_counts[a][accepted+'_'+kind] += 1
            if kind=='lost':
                impacts.append(dict(step=t,issue=item['issue'],arm=a,primary=accepted,failures=old['failed']))
            if split:
                step['arms'][a] = dict(success=state['accepted'],vector=s['contract_passed'],
                    old=kind,failed=s['failures'],marks=None if new is None else
                    [[i,c] for i,c,_ in new['marks']])
            if mask == '++' and old is not None:
                reviewed.append([t,a,tag])
        if split:
            steps.append(step)
    return dict(jobs=len(trials), ms=sum(r['ms'] for r in trials), states=dict(verdicts),
        groups={str(k):v for k,v in groups.items()}, eligible_controls=dict(controls),
        old_observed=len(reviewed), old_controlled_steps=sum(n for k,n in controls.items() if k=='++'),
        old_losses=impacts, old_loss_steps=len(set(k['step'] for k in impacts)),
        by_arm={a:dict(v) for a,v in old_counts.items()},
        first_by_test={v:dict(c) for v,c in errors.items()},
        affected_submissions={v:dict(c) for v,c in levels.items()},
        first_by_submission={v:dict(c) for v,c in failures.items()},
        split=steps,excluded=skips)


def read_plan(root):
    path = root/'export'/samples.RUN/PLAN
    items = samples.design(root)
    check(path.read_bytes() == emit(items) and len(items)==200
          and sum(1 for _ in jobs(items))==3192, 'ESLint: опись не восстановлена')
    return items


def report(root):
    items = read_plan(root)
    src = root/'export'/samples.RUN/TRIALS
    result = assess(items, rows(src))
    result['input'] = filehash(src)
    return result


if __name__=='__main__':
    here = Path(__file__).resolve().parents[1]
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode', choices=['register','verify'])
    args = cli.parse_args()
    if args.mode == 'register':
        items = samples.design(here)
        check(sum(1 for _ in jobs(items))==3192,'ESLint: изменился состав исходов')
        dest = here/'export'/samples.RUN/PLAN
        with dest.open('xb') as f:
            f.write(emit(items))
        print(len(items),filehash(dest))
    else:
        ans = report(here)
        print(ans['jobs'], ans['states'], ans['eligible_controls'], ans['old_observed'],
              len(ans['old_losses']), ans['first_by_submission'], ans['input'])
