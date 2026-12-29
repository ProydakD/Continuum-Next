"""SHA-256 точной описи Git работой по дельтам; не хеш видимого окружения."""
import re
import sys
from common import PRIVATE, FAMILIES, encode, git, lines, sha, save, utc


def manifest(key, rev):
    return git(key,'ls-tree','-r','-z','--full-tree',rev)


def collect(key):
    d=PRIVATE/key
    pool=list(lines(d/'review_pool.jsonl'))
    path=d/'trees.jsonl'
    if not pool:
        path.write_bytes(b'')
        return
    targets={rev for c in pool for rev in (c['pre_rev'],c['next_rev'])}
    spot_checks={c['pre_rev'] for c in (pool[0],pool[len(pool)//2],pool[-1])}|{pool[-1]['next_rev']}
    first,last=pool[0]['pre_rev'],pool[-1]['next_rev']
    tree={}
    for entry in manifest(key,first).split(b'\0')[:-1]:
        tree[entry.split(b'\t',1)[1]]=entry+b'\0'
    changes=git(key,'log','--reverse','--first-parent','--diff-merges=first-parent','--no-renames',
                '--format=%x00%H%x00','--raw','--no-abbrev','-z',first+'..'+last)
    parts=re.split(rb'\x00([a-f0-9]{40})\x00\x00',changes)
    assert parts[0]==b''
    rows=[]
    for i in range(-1,len(parts),2):
        rev=first if i==-1 else parts[i].decode()
        if i!=-1:
            raw=parts[i+1].lstrip(b'\n')
            if raw:
                cols=raw.split(b'\0')
                assert cols[-1]==b'' and len(cols)%2==1
                for j in range(0,len(cols)-1,2):
                    old_mode,mode,old_oid,new_oid,op=cols[j].split()
                    name=cols[j+1]
                    if op!=b'A':
                        prev=tree[name].split(b'\t',1)[0].split()
                        assert prev[2]==old_oid and prev[0]==old_mode[1:]
                    if op==b'D':
                        del tree[name]
                    else:
                        assert op in (b'A',b'M',b'T')
                        typ=b'commit' if mode==b'160000' else b'blob'
                        tree[name]=b' '.join((mode,typ,new_oid))+b'\t'+name+b'\0'
        if rev in targets:
            listing=b''.join(tree[p] for p in sorted(tree))
            if rev in spot_checks:
                assert listing==manifest(key,rev)
            rows.append(dict(rev=rev,manifest_sha256=sha(listing),entries=len(tree),
                             links=listing.count(b'120000 blob '),submodules=listing.count(b'160000 commit '),
                             direct_check=rev in spot_checks))
    assert {r['rev'] for r in rows}==targets
    path.write_bytes(b''.join(map(encode,rows)))
    print(key,len(rows),'trees checked',utc(),flush=True)


if __name__=='__main__':
    for key in sys.argv[1:] or FAMILIES:
        collect(key)
