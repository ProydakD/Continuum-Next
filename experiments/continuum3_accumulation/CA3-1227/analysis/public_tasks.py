from pathlib import Path
import sys
if __name__=='__main__':sys.path.insert(0,str(Path(__file__).resolve().parent))
from facts import check,data,digest,emit,filehash,load,rows,sha,uniq

ROOT=Path.cwd().resolve()
SOURCES='private/contract_sql/issues.jsonl'
FOLDER='export/hist02'


def selection(root):
    folder=root/FOLDER
    cards={c['step']:c for c in rows(folder/'cards.jsonl')if not c['slot']}
    plan=uniq(rows(root/'reg/hist02/plan.jsonl'))
    primary=uniq(rows(folder/'primary.jsonl'))
    old=rows(folder/'compatibility.jsonl')
    check(len(primary)==1080 and len(old)==583,'incomplete primary series')
    def accep(rid):return primary[rid]['judgment']
    first={p['step']for rid,p in plan.items()if p['role']=='main'and accep(rid)['status'] in ('judged','refused')
           and accep(rid)['success']==0}
    mismatch={r['step']for r in old if plan[r['id']]['role']=='main' and accep(r['id'])['success']==1
              and r['outcome']in ('mismatch','runtime')}
    parents={s for step in first|mismatch for s in cards[step]['ancestors']}
    return [(cards[k],dict(declined=k in first,earlier_judge_gap=k in mismatch,
                                  predecessor=k in parents))for k in sorted(first|mismatch|parents)]


def topics(root):
    from check_previous import kit,material
    import json
    bridge,_=kit()
    entries={x['step']:x for x in rows(root/'private/locked-hist02/entries.jsonl')if x['slot']==0}
    questions=[]
    for card,_ in selection(root):
        _,_,pack,_=material(bridge,card,card,entries[card['step']])
        spec=json.loads(pack['case/spec.json'])
        check(card['origin_url']=='https://github.com/sqlfluff/sqlfluff/issues/'+str(card['issue']),'link')
        questions.append(dict(issue=int(card['issue']),url=card['origin_url'],dialect=spec['dialect'],
                         rule=spec.get('rule'),configs=spec.get('configs',{})))
    questions.sort(key=lambda q:digest([274200,q['issue']]))
    check(len({q['issue']for q in questions})==len(questions)==17,'coverage')
    return questions


if __name__=='__main__':
    dest=ROOT/SOURCES
    with dest.open('xb')as f:f.write(emit(topics(ROOT)))
    print('public issue tasks',len(rows(dest)),filehash(dest))
