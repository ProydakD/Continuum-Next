"""Верификация сокращённого SQL-фрагмента из единственной ещё не выданной панели."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT=Path.cwd().resolve()
sys.path[:0]=[str(ROOT/'analysis'),str(ROOT/'lab')]
from common import load,rows,filehash,sha,check,data,save,ms,durable,inventory
from mask_screen import screen,blind

VIEW='evidence/5b827c162d881a9748fe.json'
VIEW_HASH='0145e7a47fd235352608bc2d3b74464299d35e0a5372379c37694f0a5855b0b3'
SOURCE='fragments/f92dc36b0c119210153cae325629.txt'
SOURCE_HASH='40dc086766a9d0298d0937d1952be1a7c4d534defa4bc649e4b1a915879e9d6a'


def check_preview(text,complete):
    check(sha(text.encode())==VIEW_HASH and sha(complete.encode())==SOURCE_HASH,'different evidence')
    check(complete.endswith('\n'),'missing newline')
    screen(SOURCE,complete)
    value=complete[:-1]
    packet=json.loads(text)
    check(data(packet)+b'\n'==text.encode(),'noncanonical JSON')
    snippet=packet['evidence'][18]['custom']
    prefix=value[:240]
    check(snippet==dict(n=len(value),full=SOURCE,preview=prefix+' … '+value[-120:]),'wrong preview')
    check(prefix.endswith('/* GROUP B') and value[240:249]=='Y c,c */ ','not SQL GROUP BY')
    check(len(blind.ARM.findall(text))==1,'extra match')
    # Эта проверочная проекция существует только в памяти. Передаваемый файл байт-в-байт исходный.
    snippet['preview']=value
    return screen(VIEW,(data(packet)+b'\n').decode())


def run(commit):
    base=ROOT/'private/masked/freshpanel'
    note=ROOT/'journal/mask-freshpanel.json'
    target=base/'SHA256SUMS'
    plan=ROOT/'journal/preview-rule.json'
    if commit:
        check(not note.exists() and not target.exists(),'already sealed')
    if commit or plan.exists():
        for k,h in load(plan)['frozen_files'].items():
            check(filehash(ROOT/k)==h,k)
    key_path=ROOT/'private/mask-key/freshpanel.json'
    ref_path=ROOT/'private/mask-key/fresh-references.json'
    earlier=set(load(ref_path).values())
    key=load(key_path)
    raw=ROOT/'export/fresh02/primary.jsonl'
    check(set(key)=={'fresh02'} and set(key['fresh02'])=={r['id'] for r in rows(raw)},'missing receipt')
    check((ROOT/'journal/fresh02-closed.json').exists(),'not closed')
    index=rows(base/'index.jsonl')
    check(len(index)==56 and [i['id'] for i in index]==sorted(key['fresh02'].values()) and
          len({i['id'] for i in index})==len(index),'aliases missing')
    content=inventory(base)
    content.pop('SHA256SUMS',None)
    context=set()
    for it in index:
        check(it['file']=='evidence/'+it['id']+'.json' and content[it['file']]==it['sha256'],'evidence mismatch')
        context.update(it['context'])
    check(context<=earlier and {k for k in content if k.startswith('context/')}==
          {'context/'+r+'.json' for r in context},'context not bound')
    check(sum(v.startswith('evidence/') for v in content)==len(index),'extra evidence')
    check(content[VIEW]==VIEW_HASH and content[SOURCE]==SOURCE_HASH,'wrong source')
    hits=Counter()
    for rel,h in content.items():
        p=base/rel
        check(p.resolve()==p and p.is_relative_to(base),'not local')
        raw_bytes=p.read_bytes()
        check(sha(raw_bytes)==h,'changed while screening')
        if rel==VIEW:
            n=check_preview(raw_bytes.decode(),(base/SOURCE).read_bytes().decode())
        else:
            n=screen(rel,raw_bytes.decode())
        if n:hits.update(files=1,matches=n)
    check(hits['matches']==4,'new anomalies')
    manifest=''.join(f'{h}  {f}\n' for f,h in sorted(content.items())).encode()
    receipt=dict(aliases=len(index),key=filehash(key_path),protocol=filehash(ROOT/'reg/judging.md'),
                 sources={'fresh02':filehash(raw),'hist02':filehash(ROOT/'export/hist02/primary.jsonl')},
                 inventory=sha(manifest),support=len(context),prior_aliases=filehash(ref_path),
                 projector=filehash(ROOT/'reg/fresh02/engine/f_closed.py'),screening=filehash(Path(__file__)),
                 extra=dict(serialization=hits,decoded_contact_hits=0,sql_preview=1,full_hits=0,
                            files=len(content),index=filehash(base/'index.jsonl')))
    if commit:
        durable(target,manifest)
        save(note,receipt|dict(ms=ms()))
    if note.exists():
        signed=load(note)
        check(signed==receipt|dict(ms=signed['ms']) and target.read_bytes()==manifest,'post-screen drift')
    print('freshpanel',receipt['aliases'],receipt['support'],receipt['extra'],receipt['inventory'])


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('--seal',action='store_true')
    run(a.parse_args().seal)
