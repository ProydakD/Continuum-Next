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
        private=here.parents[1]/'private'/'corpus'
        manifest=json.loads((here/'private-manifest.json').read_bytes())
        count=0
        for items in manifest.values():
            for record in items:
                check(private,record['path'],record['sha256'])
                count+=1
        print('Private:',count,'files (Git pack files not included)')


if __name__=='__main__':
    main()
