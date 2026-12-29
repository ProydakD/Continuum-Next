"""Сверка с ранее выданной описью без её перезаписи. Без --private достаточно публичной части."""
import argparse
import hashlib
import json
from pathlib import Path


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def check(root,relative,expected):
    path=(root/relative).resolve()
    if not path.is_relative_to(root) or not path.is_file() or digest(path)!=expected:
        raise ValueError('Missing or changed: '+relative)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--private',action='store_true')
    args=parser.parse_args()
    here=Path(__file__).resolve().parent
    records=(here/'SHA256SUMS').read_text('utf-8').splitlines()
    for line in records:
        checksum,name=line.split('  ',1)
        check(here,name,checksum)
    public=json.loads((here/'verification.json').read_bytes())
    check(here,'private-manifest.json',public['commitment_sha256'])
    print('Public:',len(records),'files')
    if args.private:
        private=here.parents[1]/'private'/'reserve_2'
        manifest=json.loads((here/'private-manifest.json').read_bytes())
        count=0
        for items in manifest.values():
            for record in items:
                check(private,record['path'],record['sha256'])
                count+=1
        print('Private:',count,'files (including bare Git packs)')
        present={p.relative_to(private).as_posix() for p in private.rglob('*') if p.is_file()}
        assert present=={record['path'] for items in manifest.values() for record in items}
    assert sorted(p.name for p in here.iterdir() if p.is_file() and p.name!='SHA256SUMS')==sorted(line.split('  ',1)[1] for line in records)
    for name,value in json.loads((here/'registration.json').read_bytes())['source_sha256'].items():
        check(here.parents[1],name,value)
    print('Registration and file list: OK')


if __name__=='__main__':
    main()
