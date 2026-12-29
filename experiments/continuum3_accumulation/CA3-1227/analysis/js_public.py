"""Внешние примеры к 21 открытой жалобе. Диагностика, не изменение первичной шкалы."""
import argparse
from collections import Counter
from pathlib import Path
import sys
if __name__ == '__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parent))
import esl_samples as samples
import esl_recheck as review
from facts import check, digest, emit, filehash, load, rows, sha

PLAN = 'js-public-plan.jsonl'
TRIALS = 'js-public-trials.jsonl'
ARMS = samples.ARMS
ORDER = samples.ORDER
NO_OBSERVATION = ('tool','container','other_rule','parse_config','invalid_fix')
GROUPS = ('mixed','all_pass','all_fail')


def selected(items):
    def rank(r):
        return digest(['external-js-1', r['url']])
    def control(score):
        others = [r for r in items if r['step']%4 != 1 and r['accepted']==score]
        return sorted(others,key=rank)[:7]
    mixed = [r for r in items if 0 < r['accepted'] < 4]
    check(len(mixed) == 7, 'ESLint: состав смешанных шагов')
    return sorted(mixed + control(4) + control(0),key=rank)


def ascii_code(s):
    return (isinstance(s,str) and 0 < len(s)<=420
            and all(c=='\n' or 32<=ord(c)<=126 for c in s))


def vet(case):
    check(set(case) == {'code','opts','settings','count','endColumn','output'} and
          ascii_code(case['code']) and (case['output'] is None or ascii_code(case['output'])) and
          isinstance(case['opts'],list) and type(case['count']) is int and 0<=case['count']<=6,
          'ESLint: формат примера')
    end = case['endColumn']
    check(end is None or (type(end) is int and end>=1 and case['count']==1),
          'ESLint: координата примера')
    cfg = case['settings']
    check(isinstance(cfg,dict) and set(cfg)<={'module','parserOptions'}
          and type(cfg.get('module',False)) is bool,'ESLint: настройки')
    parse = cfg.get('parserOptions',{})
    check(isinstance(parse,dict) and set(parse)<={'ecmaVersion','sourceType'}
          and type(parse.get('ecmaVersion',6)) is int and parse.get('sourceType','script') in ('script','module'),
          'ESLint: параметры парсера')


def design(root):
    chosen = selected(review.read_plan(root))
    exposed = [dict(issue=x['issue'],url=x['url'],rule=x['rule']) for x in chosen]
    lock = load(root/'journal/js-contract-queue.json')['frozen_files']
    check(sha(emit(exposed))==lock['private/contract_esl/issues.jsonl'],
          'ESLint: не восстановлена очередь автора')
    src = 'roles/contract_esl/public.jsonl'
    check(filehash(root/src)==load(root/'journal/js-contract-closed.json')['frozen_files'][src],
          'ESLint: не совпадает переданная разметка')
    public = rows(root/src)
    check(len(exposed)==len(public)==21, 'ESLint: посторонние примеры')
    batch = []
    for item,q,answer in zip(chosen,exposed,public):
        cases = answer['cases']
        check(set(answer)==set(q)|{'accessed_utc','basis','references','cases'}
              and all(q[k]==answer[k] for k in q) and len(cases)<=2 and answer['basis'].strip(),
              'ESLint: нет основания или изменена ссылка')
        for c in cases:
            vet(c)
        group = {0:'all_fail',4:'all_pass'}.get(item['accepted'],'mixed')
        batch.append(dict(item=item,group=group,author=digest(answer),cases=cases))
    check(Counter(x['group'] for x in batch)==Counter(dict.fromkeys(GROUPS,7))
          and sum(len(q['cases']) for q in batch)==31
          and sorted(x['item']['issue'] for x in batch if not x['cases'])==[3289,12737],
          'ESLint: изменён состав уточнения')
    return batch


def read_plan(root):
    batch = design(root)
    check((root/'export'/samples.RUN/PLAN).read_bytes()==emit(batch), 'ESLint: изменён план обращений')
    return batch


def experiments(batch):
    for q in batch:
        if q['cases']:
            for state in q['item']['states']:
                for attempt in (1,2,3):
                    yield q,state,attempt


def coords(q,state,n):
    return dict(step=q['item']['step'],arm=state['arm'],attempt=n,source=digest(q),edit=state['edit'])


def outcome(c,obs):
    status=obs['status']
    check(review.known_hash(obs['trace']),'ESLint: потерян хеш выдачи')
    if status in NO_OBSERVATION:
        check(set(obs)=={'status','trace'},'ESLint: текст исключения не допускается')
        return '?'
    check(status=='observed' and set(obs)=={'status','trace','count','endColumn','fixed'}
          and type(obs['count']) is int and obs['count']>=0
          and (obs['endColumn'] is None or
               (c['endColumn'] is not None and type(obs['endColumn']) is int and obs['count']==1))
          and (obs['fixed'] is None or
               (c['output'] is not None and obs['count']>=1 and review.known_hash(obs['fixed']))),
          'ESLint: поля наблюдения')
    ok = obs['count']==c['count']
    if c['endColumn'] is not None:
        ok &= obs['endColumn']==c['endColumn']
    if c['output'] is not None:
        ok &= obs['fixed']==sha(c['output'].encode())
    return '+' if ok else '-'


def validate(r,q,state,n):
    pos = coords(q,state,n)
    check(set(r)==set(pos)|{'start_ms','ms','observations'}
          and all(r[k]==pos[k] for k in pos)
          and all(type(r[k]) is int and r[k]>=0 for k in ('start_ms','ms'))
          and len(r['observations'])==len(q['cases']), 'ESLint: соответствие координат')
    return [outcome(c,x) for c,x in zip(q['cases'],r['observations'])]


def together(values):
    return '-' if '-' in values else '?' if '?' in values or not values else '+'


def classify(s,r):
    if '?' in (s,r):
        return 'unknown'
    if r=='-':
        return 'different_reference'
    return 'signal' if s=='-' else 'already'


def tally(codes):
    codes = list(codes)
    return dict(n=len(codes),each={a:{c:sum(row[i]==c for row in codes) for c in '+-?'}
                                  for i,a in enumerate(ORDER)},patterns=dict(Counter(codes)))


def assess(batch,trials):
    check(len(trials)==sum(1 for _ in experiments(batch)),'ESLint: неверное число применений')
    entries = iter(trials)
    cases,steps,skips,technical = [],[],[],[]
    for q in batch:
        item = q['item']
        step = item['step']
        primary = ''.join('+' if s['accepted'] else '-' for s in item['states'][2:])
        meta = dict(step=step,issue=item['issue'],url=item['url'],rule=item['rule'],
                    group=q['group'],primary=primary)
        if not q['cases']:
            skips.append(dict(meta,reason='requires_start_line' if item['issue']==3289 else 'ambiguous'))
            continue
        by_arm = []
        for state in item['states']:
            repeats = [next(entries) for _ in range(3)]
            marks = [validate(r,q,state,n) for n,r in enumerate(repeats,1)]
            values = []
            for i in range(len(q['cases'])):
                probes = [r['observations'][i] for r in repeats]
                stable = probes[0] == probes[1] == probes[2]
                answer = marks[0][i] if stable else '?'
                if answer=='?':
                    technical.append([step,i+1,state['arm'],probes[0]['status'] if stable else 'unstable'])
                values.append(answer)
            by_arm.append(values)
        distinguishing = []
        for j,v in enumerate(zip(*by_arm),1):
            values = ''.join(v)
            status = classify(*v[:2])
            cases.append(dict(meta,case=j,pattern=values,status=status))
            if status=='signal':
                distinguishing.append(values)
        group = ''.join(together(vals) for vals in zip(*distinguishing)) if distinguishing else None
        steps.append(dict(meta,signal=len(distinguishing),joint=group))
    def sub(group):
        examples = [x for x in cases if not group or x['group']==group]
        signals = [v for v in steps if v['joint'] and (not group or v['group']==group)]
        return dict(all_examples=tally(x['pattern'] for x in examples),
                    controls=dict(Counter(x['status'] for x in examples)),
                    signal_examples=tally(x['pattern'] for x in examples if x['status']=='signal'),
                    signal_steps=tally(x['joint'] for x in signals))
    return dict(jobs=len(trials),ms=sum(r['ms'] for r in trials),order=ORDER,
                examples=cases,steps=steps,omitted=skips,technical=technical,
                combined=sub(None),groups={g:sub(g) for g in GROUPS})


def report(root):
    path=root/'export'/samples.RUN/TRIALS
    result = assess(read_plan(root),rows(path))
    result['input']=filehash(path)
    return result


if __name__=='__main__':
    here = Path(__file__).resolve().parents[1]
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mode', choices=['register','verify'])
    args = cli.parse_args()
    if args.mode=='register':
        inputs = design(here)
        dest = here/'export'/samples.RUN/PLAN
        with dest.open('xb') as f:
            f.write(emit(inputs))
        print(len(inputs),sum(1 for _ in experiments(inputs)),filehash(dest))
    else:
        ans = report(here)
        print(ans['jobs'],len(ans['examples']),ans['combined']['controls'],
              ans['combined']['signal_steps'],ans['technical'],ans['input'])
