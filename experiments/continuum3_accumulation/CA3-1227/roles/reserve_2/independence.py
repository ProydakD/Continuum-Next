"""Полная пересечённость commit IDs и сходство выбранного компонента на границе окна."""
from collections import defaultdict
from itertools import combinations
import sys
from common import OLD, PRIOR_DATA
import re
import zlib
from common import PRIVATE, FAMILIES, HERE, git, json, lines, save, sha
from mine import CODE, OLD_CODE, TEST, EXCLUDE, BAD_PATH, WINDOW
from qualify import read_blobs

SOURCE={**OLD_CODE,**CODE,'dev':r'more_itertools/[^/]+\.py'}


def source_oids(key,rev):
    keep={}
    for entry in git(key,'ls-tree','-r','-z','-l',rev).split(b'\0')[:-1]:
        info,name=entry.split(b'\t',1)
        mode,typ,oid,size=info.split()
        path=name.decode('utf-8','replace')
        if typ!=b'blob' or mode!=b'100644' or not 128<=int(size)<=1_000_000:
            continue
        if not re.fullmatch(SOURCE[key],path) or TEST.search(path) or BAD_PATH.search(path) or EXCLUDE.search(path):
            continue
        keep[oid.decode()]=int(size)
    return keep


def profile(body):
    body=re.sub(rb'(?m)^\s*(?:#|//).*$',b'',body)
    tokens=re.findall(rb'[A-Za-z_$][A-Za-z0-9_$]*|[0-9]+|[^\s\w]',body)
    return {zlib.crc32(b' '.join(tokens[i:i+9])) for i in range(len(tokens)-8)}


def main():
    repos={}
    roots={}
    commits={}
    oids={}
    signatures={}
    prefixes=defaultdict(list)
    near=defaultdict(list)
    keys=sys.argv[1:]
    assert keys and keys==[k for k in FAMILIES if k in keys]
    for key in [*OLD,'dev',*keys]:
        base=PRIVATE if key in FAMILIES else PRIOR_DATA
        local=base/key/'git.json' if key in FAMILIES else base/(key+'.git.json')
        meta=json.loads(local.read_bytes())
        assert meta['shallow']=='false'
        commits[key]=set(git(key,'rev-list',meta['head']).splitlines())
        roots[key]=set(meta['roots'])
        if key=='dev':
            rev=meta['head']
        else:
            cutoff=1640995200 if key=='r07' else WINDOW[1]
            rev=[c['rev'] for c in lines(base/key/'history.jsonl') if c['ct']<cutoff][-1]
        ids=source_oids(key,rev)
        oids[key]=set(ids)
        count=0
        for oid,body in read_blobs(key,ids):
            grams=profile(body)
            if len(grams)<80:
                continue
            count+=1
            prefix=sorted(grams)[:len(grams)//5+1]
            candidates=set()
            for item in prefix:
                candidates.update(prefixes[item])
            for older,other in sorted(candidates):
                if older==key:
                    continue
                prev=signatures[(older,other)]
                if min(len(grams),len(prev))*5<max(len(grams),len(prev))*4:
                    continue
                intersection=len(prev & grams)
                similarity=intersection/(len(prev)+len(grams)-intersection)
                if similarity>=.8:
                    near[(older,key)].append(dict(oids=[other,oid],jaccard=round(similarity,6)))
            signatures[(key,oid)]=grams
            for item in prefix:
                prefixes[item].append((key,oid))
        repos[key]=dict(repo=meta['repo'],head=meta['head'],reference_snapshot=rev,history=len(commits[key]),
                 root_count=len(roots[key]),fork=meta.get('github',{}).get('fork'),
                 source_blob_count=len(ids),profiles=count,root_ids=sorted(roots[key]))
        print(key,len(commits[key]),len(ids),count,flush=True)
    pairs=[]
    for a,b in combinations(repos,2):
        if a not in keys and b not in keys:
            continue
        pairs.append(dict(pair=[a,b],common_roots=len(roots[a]&roots[b]),shared_commits=len(commits[a]&commits[b]),
                   equal_source_blobs=len(oids[a]&oids[b]),near_source_blobs=near[(a,b)]))
    save(HERE/'independence.json',dict(repositories=repos,pairs=pairs))
    print(len(pairs),'pairs; overlap flags:',sum(any((p['common_roots'],p['shared_commits'],p['equal_source_blobs'],p['near_source_blobs'])) for p in pairs))


if __name__=='__main__':
    main()
