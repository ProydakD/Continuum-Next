"""Без доступа к ответам. Нормализованные заголовки, токены и отпечатки кода."""
import argparse
import ast
from collections import Counter,defaultdict
import hashlib
import itertools
from pathlib import Path
import re
import sys
import unicodedata
sys.path.insert(0,str(Path('lab').resolve()))
from common import load,rows,filehash,sha,digest,save,check

FAMILIES=('p02','p03','p05','r02','r06')


def words(text):
    return re.findall(r'[\w]+',unicodedata.normalize('NFKC',text).casefold())


def titles():
    docs={}
    sources={}
    for project in FAMILIES:
        root=Path('private/corpus')/project
        for name in ('opening_titles.jsonl','deduplicated.jsonl'):
            sources[(root/name).as_posix()]=filehash(root/name)
        op={r['number']:r['opening_title'] for r in rows(root/'opening_titles.jsonl')}
        for r in rows(root/'deduplicated.jsonl'):
            key=project+':'+r['id']
            t=[a for a in r['requirement_refs'] if a['event_precedes_change'] and a['number'] in op]
            check(t,'no pre-solution title')
            for i,a in enumerate(t):
                title=op[a['number']]
                check(sha(title.encode())==a['opened']['title_sha256'],'title drift')
                docs[key+':'+str(i)]=(project,title,r['code_delta_sha256'],r['patch_sha256'],a['opened']['body_sha256'])
    for p in sorted(Path('private/oracle').glob('*/*/task.txt')):
        sources[p.as_posix()]=filehash(p)
        key='mi:'+p.parent.name
        docs[key]=('mi',p.read_text('utf8'),None,None,None)
    check(sum(v[0]=='mi' for v in docs.values())==43,'missing development')
    return docs,sources


def score(a,b):
    return len(a&b)/len(a|b) if a and b else 0


def compare(docs):
    pairs={}
    seen=defaultdict(list)
    for key,value in docs.items():
        for field,h in zip(('code','patch','body','title'),(*value[2:],digest(words(value[1])))):
            if h and h!=sha(b''): seen[field,h].append(key)
    for (field,h),keys in seen.items():
        for pair in itertools.combinations(sorted(keys),2):
            pairs.setdefault(pair,set()).add(field)
    tokens={k:set(words(v[1])) for k,v in docs.items()}
    texts={k:' '.join(words(v[1])) for k,v in docs.items()}
    substr={k:{v[i:i+5] for i in range(len(v)-4)} for k,v in texts.items()}
    tops={}
    visited=0
    for a,b in itertools.combinations(sorted(docs),2):
        if docs[a][0]==docs[b][0]:continue
        family=':'.join(sorted((docs[a][0],docs[b][0])))
        visited+=1
        if not (tokens[a]&tokens[b]):continue
        sw=score(tokens[a],tokens[b])
        if sw<0.24 and 'mi' not in family: continue
        sg=score(substr[a],substr[b])
        if sw>=.7 and min(len(tokens[a]),len(tokens[b]))>=4:
            pairs.setdefault((a,b),set()).add('words')
        if sg>=.6 and min(len(texts[a]),len(texts[b]))>=20:
            pairs.setdefault((a,b),set()).add('shingles')
        if sw>tops.get(family,{}).get('words',-1):
            tops[family]=dict(words=round(sw,4),shingles=round(sg,4),a=a,b=b)
    x=[dict(a=a,b=b,reason=sorted(kinds)) for (a,b),kinds in sorted(pairs.items())
       if docs[a][0]!=docs[b][0]]
    return dict(pairs=visited,strong=x,top_word_overlap=tops)


def dev_domain(docs):
    code=Path('private/oracle/cases/001-0/visible/streams.py').read_bytes()
    names=[n.name for n in ast.parse(code).body if isinstance(n,ast.FunctionDef)]
    refs=defaultdict(list)
    for k,v in docs.items():
        if v[0]=='mi':continue
        for word in set(words(v[1])) & set(names):
            refs[word].append(k)
    return dict(functions=names,matched=refs,checked=len(docs)-43)


if __name__=='__main__':
    docs,source=titles()
    result=dict(screen=compare(docs),analysis=dev_domain(docs),inputs=source,
                count=Counter(x[0] for x in docs.values()),method_sha=filehash(__file__))
    save(Path(sys.argv[1]),result)
    print(result['count'],'cross-family',result['screen']['pairs'],'flags',len(result['screen']['strong']),
          'dev function name matches',{k:len(v) for k,v in result['analysis']['matched'].items()})
    print('flags',result['screen']['strong'][:10])
