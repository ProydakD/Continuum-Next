"""Вторая, независимая от основной оценки проверка содержания длинных условий D."""
from collections import Counter,defaultdict
from pathlib import Path
import argparse
import sys
if __name__=='__main__':sys.path.insert(0,str(Path(__file__).resolve().parent))
import metadata_trace
from facts import check,digest,emit,filehash,load,rows,uniq,sha

ROOT=Path.cwd().resolve()
SERIES={'hist02':'lex_q','hist05':'lex_j'}
LABELS={'detail':{'scope','topic','case','unknown'},'lesson':{'absent','stated','unknown'}}
# Методические пробы автора. Это не тексты участников.
TRAIN={
 'hist02':(
    'Historical SQL package, Python 3.13, ANSI dialect, offline; no database used.',
    'MySQL 8.0, local parse only, Python tooling without external services',
    'Local lint and formatting in SQLFluff using Postgres dialect, offline Python',
    'Historical package, local SQL parse via Linter in Snowflake dialect, no network',
    'SQL, a qualified table name with two quoted parts, local parser in ANSI mode',
    'SQLite dialect, ORDER BY two columns with conflicting directions, parse only',
    'Offline linting, newline immediately after SELECT and before a wildcard',
    'Python, MySQL dialect, test a numeric DEFAULT of 0 with a NOT NULL column',
    'ANSI in local parser: a single unclosed parenthesis after FROM is rejected',
    'Historical parser: adding a trailing comma after the last column causes a parse error',
    'PostgreSQL local formatting: preserve the leading minus when the literal is negative',
    'Local SQL parser: a quoted name containing one dot produced a single identifier'),
 'hist05':(
    'Historical local package, lint only, Node.js 24 and no network',
    'Local ESLint tool in JavaScript mode, ECMAScript 2022 and no module downloads',
    'Offline testing via the local JavaScript linter and formatter only, under Node',
    'JavaScript package local environment; Node.js CommonJS; sourceType script',
    'JS linting on an object literal with duplicate computed keys, offline only',
    'JavaScript, a newline between return and a parenthesized expression',
    'Local linter: empty arrow function body with a single trailing comment',
    'Node, ES modules, import of two names referring to the same exported alias',
    'JavaScript: an object property named with a digit requires quotes when it starts with zero',
    'A missing comma after a spread element caused a syntax error in this test',
    'Local lint: a trailing line comment inside an empty block suppressed the warning',
    'Node offline: on computed object keys, do not move a preceding comment when fixing')
}


def key(run,signature):
    return digest([274200,'short-line',run,signature])[:20]


def controls(run):
    records={}
    for i,text in enumerate(TRAIN[run]):
        ident=key(run,digest(text))
        records[ident]=dict(detail='scope' if i<4 else 'case',lesson='stated' if i>=8 else 'absent')
    check(len(records)==12,'controls')
    return records


def matching(witness,current,previous):
    exact=set()
    task=witness['token']
    matches=[h for c in current if c['call']==witness['call']
             for entry in c['read'] if entry['task']==task
             for h in entry['claims'] if h['id']==witness['claim']]
    check(len(matches)==1,'ambiguous task and assertion')
    for m in matches[0]['observations']:
        if m['characters']<32 or not m['conditions']:continue
        for c in previous:
            if c['call'] not in witness['matching_first_calls']:continue
            if any(w['task']==task and all(w[k]==m[k]for k in ('conditions','characters','source'))
                   for w in c['written']):
                exact.add(m['conditions'])
    check(exact,'lost original condition')
    return sorted(exact)


def select(root,run):
    _,positions=metadata_trace.report(root,run)
    cards=uniq(rows(root/'reg'/run/'plan.jsonl'))
    metadata=uniq(rows(root/'export'/run/'metadata-calls.jsonl'))
    items=[]
    for q in positions:
        if not(q['prior'] and q['linked'] and q['lag']>10 and q['exact_early_32'] and
               q['action']=='recheck' and not q['claim_text'] and not q['evidence_text']):continue
        here,source=q['id'],q['by']
        if cards[here]['arm']!='D':continue
        check(cards[source]['arm']=='D' and cards[source]['step']==q['origin'],'wrong origin')
        for signature in matching(q,metadata[here]['calls'],metadata[source]['calls']):
            items.append(dict(key=key(run,signature),signature=signature,id=here,call=q['call'],token=q['token'],
                         claim=q['claim'],position=digest(q),origin=source,step=q['origin'],role=cards[here]['role']))
    check(len(items)==len({(r['key'],r['position'])for r in items}),'duplicate reading')
    return items


def prepare_text(root,lab,run,items):
    sys.path.insert(0,str(root/'lab'))
    import blind
    import integrity
    primary=uniq(rows(root/'export'/run/'primary.jsonl'))
    seen={key(run,digest(t)):t for t in TRAIN[run]}
    for r in items:
        alias=r['key']
        if alias in seen:continue
        p=primary[r['id']]
        c=next(c for c in p['calls']if c['index']==r['call'])
        trace=lab/p['source']/'trace.jsonl'
        check(trace.resolve()==trace and filehash(trace)==p['artifacts']['trace.jsonl'],'wrong local evidence')
        body=rows(trace)[c['done']]['body']['result']
        check(digest(body)==c['returned'],'wrong full response')
        observed={e['conditions']for t in body.get('current',body).get('matches',[]) if digest(t['task_id'])==r['token']
                  for claim in t.get('claims',[])if digest(claim['id'])==r['claim']
                  for e in claim['evidence']if digest(e.get('conditions'))==r['signature']}
        check(len(observed)==1,'ambiguous observation')
        text=blind.clean(observed.pop())
        integrity.privacy('inspection.txt',text.encode())
        check(not any(p.search(text)for p in [blind.BRAND,blind.ARM,blind.ROOT,blind.EMAIL]),'review exposure')
        seen[alias]=text
    check(len(seen)==len({t['signature']for t in items})+12,'alias collision')
    return {i:dict(id=i,text=t) for i,t in sorted(seen.items())}


def labels(row):
    check(set(row)=={'id',*LABELS} and
          all(v in LABELS[k]for k,v in row.items()if k in LABELS),'invalid classification')
    return {k:row[k]for k in LABELS}


def read(root,role,wanted):
    content=rows(root/'roles'/role/'grades.jsonl')
    check([r['id']for r in content]==sorted(wanted),'incomplete or reordered labels '+role)
    return {r['id']:labels(r) for r in content}


def roster(items,run):
    real={row['key']for row in items}
    check(real.isdisjoint(controls(run)) and len(real)==len({r['signature']for r in items}),'key collision')
    return real.union(controls(run))


def split(root,run,items):
    wanted=roster(items,run)
    a,b=(read(root,SERIES[run]+suffix,wanted)for suffix in 'ab')
    return a,b,{i for i in wanted if a[i]!=b[i]}


def decision(first,second,third=None):
    out={}
    for k in LABELS:
        values=[first[k],second[k]]
        if values[0]!=values[1]:
            check(third is not None,'missing arbitration')
            values.append(third[k])
        mode,count=Counter(values).most_common(1)[0]
        out[k]=mode if count>1 else 'unknown'
    return out


def describe(grades,indices):
    items=[grades[k]for k in indices]
    return dict(n=len(items),**{field:dict(Counter(x[field]for x in items))for field in LABELS},
                explicit_cases=sum(x['detail']=='case'and x['lesson']=='stated' for x in items))


def members(root,run):
    names=[SERIES[run]+s for s in 'ab']
    third=SERIES[run]+'c'
    if (root/'roles'/third/'grades.jsonl').is_file():names.append(third)
    return names


def report(root,run):
    selection=select(root,run)
    a,b,disputed=split(root,run,selection)
    roles=members(root,run)
    check(bool(disputed)==(len(roles)==3),'unexpected adjudication roster')
    third=read(root,roles[2],disputed)if disputed else {}
    result={k:decision(a[k],b[k],third.get(k)) for k in sorted(a)}
    real=sorted(set(result)-set(controls(run)))
    exact=[sum(v[i]==g for i,g in controls(run).items())for v in (a,b)]
    summary={}
    for kind in ('all','main','probe'):
        chosen=[x for x in selection if kind=='all' or x['role']==kind]
        keys=[x['key']for x in chosen]
        summary[kind]=dict(positions=len({x['position']for x in chosen}),appointments=len({x['id']for x in chosen}),
                           distinct=describe(result,sorted(set(keys))),delivered=describe(result,keys))
    return dict(roles=roles,calibration=exact,calibrated=min(exact)>=10,
                disputed=len(disputed),disputed_real=sum(i in disputed for i in real),
                agreements={k:sum(a[i][k]==b[i][k]for i in real)for k in LABELS},
                observed=summary,ratings={i:result[i]for i in real},links=selection)


def local(root,lab,run):
    items=select(root,run)
    task=prepare_text(root,lab,run,items)
    _,_,subset=split(root,run,items)
    for i,role in enumerate(members(root,run)):
        wanted=sorted(task if i<2 else subset)
        expected=emit(task[k]for k in wanted)
        source=lab/'private'/role/'items.jsonl'
        check(expected==source.read_bytes(),'changed input for '+role)
        read(root,role,wanted)
    return len(items)


def main(args):
    run=args.run
    prefix=SERIES[run]
    gate=load(ROOT/'journal/clue-method.json')
    for f,h in gate['frozen_files'].items():check(filehash(ROOT/f)==h,'changed rule')
    check((ROOT/'journal'/f'{run}-closed.json').is_file(),'row open')
    if args.action=='final':
        summary=report(ROOT,run)
        print(run,summary['observed'],summary['calibration'],summary['disputed_real'],local(ROOT,ROOT,run))
        return
    selected=select(ROOT,run)
    if args.action=='split':
        _,_,subset=split(ROOT,run,selected)
        print(run,'disagreements',len(subset),'of',len(roster(selected,run)))
        return
    tasks=prepare_text(ROOT,ROOT,run,selected)
    if args.action=='initial':
        roles=[prefix+s for s in 'ab']
        wanted=sorted(tasks)
    else:
        _,_,subset=split(ROOT,run,selected)
        check(subset,'no arbitration')
        roles=[prefix+'c']
        wanted=sorted(subset)
    body=emit(tasks[k]for k in wanted)
    for role in roles:
        dst=ROOT/'private'/role/'items.jsonl'
        check(dst.resolve()==dst and not dst.exists(),'not a new directory')
        with dst.open('xb') as f:f.write(body)
        print(role,len(wanted),sha(body))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('run',choices=tuple(SERIES))
    p.add_argument('action',choices=['initial','split','third','final'])
    main(p.parse_args())
