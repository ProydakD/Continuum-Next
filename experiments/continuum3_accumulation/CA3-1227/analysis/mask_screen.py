"""Дополнительная проверка невыданной маски после остановки на сериализации JSON."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT=Path.cwd().resolve()
sys.path[:0]=[str(ROOT/'analysis'),str(ROOT/'lab')]
import blind
from common import load,rows,filehash,sha,check,data,save,ms,durable,emit,digest,inventory

RUN={'histpanel':'hist02','eslpanel':'hist05','freshpanel':'fresh02'}


def strings(value):
    if isinstance(value,str):
        yield value
    elif isinstance(value,list):
        for child in value:yield from strings(child)
    elif isinstance(value,dict):
        for k,child in value.items():
            yield k
            yield from strings(child)


def screen(rel,text):
    decoded=rel.endswith('.json')
    for rule in (blind.BRAND,blind.ROOT,blind.ARM):
        check(not rule.search(text),'masked artifact requires review: '+rel)
    count=0
    for hit in blind.EMAIL.finditer(text):
        # В текстовом значении не должно быть ни одного совпадения. На сериализации допускаем
        # исключительно техническую букву escape-кода без локальной части адреса.
        check(decoded and hit.start()>0 and text[hit.start()-1]=='\\' and
              hit.group().split('@',1)[0] in ('n','n-','n+'),'contact-like sequence: '+rel)
        count+=1
    if decoded:
        item=json.loads(text)
        check(text.encode()==data(item)+b'\n','noncanonical JSON: '+rel)
        for value in strings(item):
            check(not any(rule.search(value) for rule in (blind.EMAIL,blind.BRAND,blind.ROOT,blind.ARM)),
                  'decoded value requires review: '+rel)
    return count


def inspect(suite):
    dest=ROOT/'private/masked'/suite
    key_path=ROOT/'private/mask-key'/(suite+'.json')
    run=RUN[suite]
    raw=ROOT/'export'/run/'primary.jsonl'
    key=load(key_path)
    check(set(key)=={run} and set(key[run])=={r['id'] for r in rows(raw)},'different receipt list')
    check((ROOT/'journal'/f'{run}-closed.json').exists(),'not closed')
    index=rows(dest/'index.jsonl')
    check(len(index)==len(key[run]) and [i['id'] for i in index]==sorted(key[run].values()) and
          len({i['id'] for i in index})==len(index),'aliases missing')
    content=inventory(dest)
    content.pop('SHA256SUMS',None)
    for it in index:
        check(it['file']=='evidence/'+it['id']+'.json' and content[it['file']]==it['sha256'],'evidence mismatch')
    check(sum(v.startswith('evidence/') for v in content)==len(index),'extra evidence')
    hits=Counter()
    for rel,h in content.items():
        p=dest/rel
        check(p.resolve()==p and p.is_relative_to(dest),'not local')
        raw_bytes=p.read_bytes()
        check(sha(raw_bytes)==h,'changed while screening')
        n=screen(rel,raw_bytes.decode())
        if n:hits.update(files=1,matches=n)
    check(hits['matches']>0,'no original transport anomaly to register')
    projector=ROOT/('reg/fresh02/engine/f_closed.py' if run=='fresh02' else 'analysis/blind.py')
    receipt=dict(aliases=len(index),key=filehash(key_path),protocol=filehash(ROOT/'reg/judging.md'),
                 sources={run:filehash(raw)},projector=filehash(projector),screening=filehash(Path(__file__)),
                 extra=dict(serialization=hits,decoded_hits=0,files=len(content),index=filehash(dest/'index.jsonl')))
    if run=='fresh02':
        receipt.update(support=sum(k.startswith('context/') for k in content),
                       prior_aliases=filehash(ROOT/'private/mask-key/fresh-references.json'))
        receipt['sources']['hist02']=filehash(ROOT/'export/hist02/primary.jsonl')
    manifest=''.join(f'{h}  {f}\n' for f,h in sorted(content.items())).encode()
    return receipt|dict(inventory=sha(manifest)),manifest


def seal(suite,commit):
    note=ROOT/'journal'/('mask-'+suite+'.json')
    target=ROOT/'private/masked'/suite/'SHA256SUMS'
    if commit:check(not target.exists() and not note.exists(),'already sealed')
    receipt,manifest=inspect(suite)
    if commit:
        for k,h in load(ROOT/'journal/screening-transport.json')['frozen_files'].items():
            check(filehash(ROOT/k)==h,k)
        durable(target,manifest)
        save(note,receipt|dict(ms=ms()))
    if note.exists():
        signed=load(note)
        check(signed==receipt|dict(ms=signed['ms']) and target.read_bytes()==manifest,'post-screen drift')
    print(suite,receipt['aliases'],receipt['extra'],receipt['inventory'])


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('suite',choices=RUN)
    a.add_argument('--seal',action='store_true')
    opt=a.parse_args()
    seal(opt.suite,opt.seal)
