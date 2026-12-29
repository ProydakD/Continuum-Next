"""Проверка достижимости файлов, условий сборки и источников до ручной приёмки."""
from collections import Counter
import io
import re
import sys
from common import PRIVATE, FAMILIES, RULES, encode, git, json, lines, save, sha, utc

LICENSE_NAMES=('LICENSE','LICENSE.txt','LICENSE.md','LICENSE.rst','LICENSE-MIT','COPYING','LICENCE')
PYTHON=('pyproject.toml','setup.cfg','setup.py','tox.ini','pytest.ini','requirements.txt',
       'requirements_dev.txt','tests/runtests.py','tests/requirements/py3.txt','tests/requirements/py3.6.txt','Pipfile.lock','poetry.lock','uv.lock')
NODE=('package.json','yarn.lock','package-lock.json','pnpm-lock.yaml','.nvmrc','.node-version','jest.config.js','Makefile')
LOCK={'yarn.lock','package-lock.json','pnpm-lock.yaml','Pipfile.lock','poetry.lock','uv.lock'}


def batch_check(key, specs):
    uniq=list(dict.fromkeys(specs))
    out=git(key,'cat-file','--batch-check=%(objectname) %(objecttype) %(objectsize)',
            input=''.join(v+'\n' for v in uniq).encode())
    raw=out.decode('utf-8','strict').splitlines()
    assert len(raw)==len(uniq)
    answer={}
    for spec,row in zip(uniq,raw):
        match=re.fullmatch(r'([a-f0-9]{40}) blob ([0-9]+)',row)
        if match:
            answer[spec]={'oid':match.group(1),'bytes':int(match.group(2))}
    return answer


def read_blobs(key,oids):
    oids=list(dict.fromkeys(oids))
    if not oids:
        return
    stream=io.BytesIO(git(key,'cat-file','--batch',input=''.join(v+'\n' for v in oids).encode()))
    for oid in oids:
        h,typ,size=stream.readline().decode().strip().split()
        assert oid==h and typ=='blob'
        body=stream.read(int(size))
        assert stream.read(1)==b'\n'
        yield oid,body
    assert stream.read(1)==b''


def license_family(body):
    t=re.sub(rb'\s+',b' ',body.lower())
    # The first Sphinx licence precedes separate, unrelated third-party notices.
    if b'redistribution and use' in t[:400]:
        t=t[:1600]
    if all(s in t for s in (b'permission is hereby granted',b'free of charge',b'without restriction',b'provided',b'without warranty')):
        return 'MIT'
    if all(s in t for s in (b'redistribution and use',b'source and binary forms',b'conditions',b'disclaimer')):
        if b'neither the name' in t or b'endorse or promote' in t:
            return 'BSD-3-Clause'
        return 'BSD-2-Clause'
    if b'apache license' in t and b'version 2.0' in t:
        return 'Apache-2.0'
    return 'unknown'


def resolve(key):
    dest=PRIVATE/key
    cards=list(lines(dest/'candidates.jsonl'))
    linked=[c for c in cards if len(c['prior_evidence'])==1]
    build_paths=PYTHON if FAMILIES[key][2]=='python' else NODE
    lookups=[]
    for c in linked:
        pre,post=c['pre_rev'],c['next_rev']
        lookups.extend(pre+':'+p for p in (*LICENSE_NAMES,*build_paths,*c['source_paths'],*c['test_paths']))
        lookups.extend(post+':'+p for p in (*c['source_paths'],*c['test_paths']))
    blobs=batch_check(key,lookups)
    licenses={oid:{'sha256':sha(body),'signature':license_family(body)}
              for oid,body in read_blobs(key,[b['oid'] for spec,b in blobs.items() if spec.split(':',1)[1] in LICENSE_NAMES])}
    reasons=Counter()
    qualified=[]
    decisions=[]
    source=json.loads((PRIVATE/key/'git.json').read_bytes())
    for c in reversed(cards):
        rejected=None
        if not c['prior_evidence']:
            rejected='no_explicit_prior_issue'
        elif len(c['prior_evidence'])!=1:
            rejected='ambiguous'
        elif source.get('github',{}).get('fork') is not False or source['shallow']!='false':
            rejected='missing_provenance'
        else:
            pre,post=c['pre_rev'],c['next_rev']
            def select(rev, names):
                return {p:blobs[rev+':'+p] for p in names if rev+':'+p in blobs}
            pre_licenses=select(pre,LICENSE_NAMES)
            manifests=select(pre,build_paths)
            inputs=select(pre,c['source_paths']+c['test_paths'])
            outputs=select(post,c['source_paths']+c['test_paths'])
            for item in pre_licenses.values():
                item.update(licenses[item['oid']])
            evidence=next(r for r in c['requirement_refs'] if r['number']==c['prior_evidence'][0])
            event=evidence['opened']
            assert max(event['created'],event['updated'],event['file_hour']+3600)<c['earliest_git_timestamp']
            if not pre_licenses or not all(item['signature'] in RULES['admissible'] for item in pre_licenses.values()):
                rejected='license_manual'
            elif not all(item['signature']==FAMILIES[key][1] for item in pre_licenses.values()):
                rejected='unexpected_license'
            elif not any(p in manifests for p in ('setup.py','setup.cfg','pyproject.toml','package.json')):
                rejected='build_unknown'
            elif not set(c['source_paths'])&inputs.keys():
                rejected='no_existing_production'
            elif not all(p in outputs for p in c['test_paths']+c['source_paths']):
                rejected='deletions'
            elif any(x['bytes']>2_000_000 for x in outputs.values()):
                rejected='large_file'
            elif len({item['signature'] for item in pre_licenses.values()})!=1:
                rejected='license_ambiguous'
            else:
                c['license']=next(iter(pre_licenses.values()))['signature']
                c['license_status']='root_text_signature_only'
                if source['github'].get('license') not in RULES['admissible']:
                    c['license_status']='mixed_notices_manual_review_required'
                c['license_files']=pre_licenses
                c['build_manifests']=manifests
                c['lockfile_seen']=bool(LOCK&manifests.keys())
                c['inputs']=inputs
                c['outputs']=outputs
                c['evidence']=evidence
                c['requirement_refs']=[evidence]
                c['event_before_earliest_git_timestamp']=True
                c['evidence_type']='GH Archive opening event via github_events'
                c['status']='pending_semantic_and_runtime_review'
                c['stratum']=None
                c['expected_behavior']=None
                c['oracle_replay']=None
                c['independent_review']=None
                c['environment_digest']=None
                qualified.append(c)
        decisions.append(dict(id=c['id'],outcome=rejected or 'review_pool'))
        if rejected:
            reasons[rejected]+=1
    qualified.reverse()
    (dest/'review_pool.jsonl').write_bytes(b''.join(map(encode,qualified)))
    (dest/'screening.jsonl').write_bytes(b''.join(map(encode,reversed(decisions))))
    out=dict(utc=utc(),candidates=len(cards),linked=len(linked),review_pool=len(qualified),rejections=reasons,
             licenses=Counter(c['license'] for c in qualified),explicit_relations=Counter(c['evidence']['relation'] for c in qualified),
             locks=sum(c['lockfile_seen'] for c in qualified),test_signals=Counter(c['test_signal'] for c in qualified))
    save(dest/'screening.json',out)
    print(key,out,flush=True)


if __name__=='__main__':
    for key in sys.argv[1:]:
        resolve(key)
