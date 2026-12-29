"""Сборка в НОВОМ каталоге; сырые ответы и профили не являются данными поставки."""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import time
import zipfile

from facts import check, data, digest, emit, filehash, load, rows, sha
import book
import panels
import eslpanels
import integrity

ROOT=Path.cwd().resolve()
MAX_PATH=210
FULL=('lab','field','fresh','kit','tests','reg','analysis','journal','evidence','roles/runner','roles/controls',
      'roles/continuum','roles/corpus','roles/method','roles/depth','roles/metering',
      'roles/reserve_2','roles/adjudicate_r02','roles/sensitivity_p02','roles/sensitivity_p05',
      'roles/field_r09','roles/field_r11','roles/review_probes_p02','roles/review_probes_p05','roles/timing_review')
BIN=('env','gate','fresh_build','install','operations','protect','roles','status','tech','wire','recover104','recover165','capture233','recover233','timecut','timecut_terminal','timecut_owner','timecut_esl')
# Не публикуются реальные строки задач и тестов, архивы исходников или содержимое профилей.
SMALL=('oracle/README.md','field_p02/results.json','field_p03/summary.json','field_p05/summary.json',
       'field_r02/README.md','field_r06/summary.json','chronology_r02/summary.json','chronology_p02/results.json',
       'chronology_p05/summary.json','probes_p02/RESULTS.json','probes_p05/v2/runs/proof.json',
       'probes_r02/summary.json','red_team_design/REPORT.ru.md','red_team_design/S1.ru.md',
       'red_team_design/s1.freeze.json','red_team_design/s1.controls.json','red_team_design/score_supplement.py')
REDACT=('reg/chronology.md','reg/depth.md','reg/field-bridge.md','reg/oracle-field.md',
        'roles/field_p03/README.md','roles/field_p05/README.md','roles/field_r11/README.md')
FIELD_CODE=('roles/field_p02/judge.py','roles/field_p02/projection_judge.py','roles/field_p02/rule_judge.py',
            'roles/field_p02/runner.py','roles/field_p05/judge.cjs','roles/field_p05/judge-v2.cjs',
            'roles/field_p05/judge-v3.cjs','roles/field_p05/judge-es.cjs','roles/field_r02/judge.py',
            'roles/field_r02/call.cjs','roles/bridge_p02/bridge.py','roles/bridge_p02/p02_io.py',
            'roles/bridge_p05/bridge.py','roles/bridge_r02/bridge.py','roles/probes_p02/probes.py',
            'roles/probes_p05/probes.py','roles/probes_r02/probes.py')
EXTENSIONS={'.py','.txt','.md','.log','.cjs','.json','.jsonl','.sha256','.tsv',''}
ALL_RUNS=integrity.RUNS


def clean_name(tag):
    check(re.fullmatch('[a-z][a-z0-9-]{0,29}',tag),'new trial name required')


def put(path,content):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('xb') as f:
        f.write(content)


def inputs(recipe):
    selected={'verify.py',*REDACT,*FIELD_CODE}
    selected.update('bin/'+name+'.py' for name in BIN)
    selected.update('roles/'+f for f in SMALL)
    dirs=list(FULL)
    if (ROOT/'roles/fresh_p02/SHA256SUMS').is_file():dirs.append('roles/fresh_p02')
    for project in ('field_p02','field_p03','field_p05','field_r06','chronology_p02','chronology_p05',
                    'chronology_r02','bridge_p02','bridge_p05','bridge_r02','probes_p02','probes_p05','probes_r02'):
        selected.add(f'roles/{project}/README.md')
    for run in ALL_RUNS+('reserve02','fresh02'):
        for name in ('cards.jsonl','transitions.jsonl','gate.json','source-revisions.jsonl','compatibility-gate.jsonl',
                     'behavior-inputs.jsonl','behavior-checks.jsonl'):
            f=ROOT/'export'/run/name
            if f.is_file():selected.add(f.relative_to(ROOT).as_posix())
    for name in recipe['measured']:
        dirs.append('export/'+name)
        if name in ('hist02','hist05'):
            import clues
            if (ROOT/'journal'/('clue-'+clues.SERIES[name][-1]+'-done.json')).is_file():
                dirs.extend('roles/'+reader for reader in clues.members(ROOT,name))
            role='cause_sql' if name=='hist02' else 'cause_esl'
            if (ROOT/'journal'/(role.replace('_','-')+'-done.json')).is_file():
                dirs.append('roles/'+role)
    dirs.append('export/upkeep/clean1')
    if (ROOT/'export/factorial/series1/run.json').is_file():
        dirs.extend(['export/factorial/'+tag for tag in ('smoke1','smoke2','series1')])
    if 'hist02' in recipe['measured'] and (ROOT/'journal/public-cases-applied-done.json').is_file():
        dirs.append('roles/contract_sql')
    if 'hist05' in recipe['measured'] and (ROOT/'journal/js-contract-closed.json').is_file():
        dirs.append('roles/contract_esl')
    for panel in recipe['panels']:
        dirs.extend(['export/review/'+panel['suite'],'export/control/'+panel['suite'],'roles/'+panel['auditor']])
        reviewers=load(ROOT/'export/review'/panel['suite']/'source.json')
        for role in reviewers['roles']+([reviewers['third']] if reviewers['third'] else []):
            dirs.append('roles/'+role)
            namespace=eslpanels if panel['suite']=='eslpanel' else panels
            dirs.extend('roles/'+member for member in namespace.roles(ROOT,role))
    if recipe['kind']!='rehearsal':
        dirs.extend(['interpretation'])
        selected.update(('RUN.md','RESUME.md'))
    if recipe['kind']=='delivery':
        dirs.append('roles/replication')
    for name in dirs:
        folder=ROOT/integrity.candidate(name)
        check(folder.is_dir() and folder.resolve()==folder, 'missing component '+name)
        for rel,p in integrity.walk(folder):
            if '__pycache__' in p.parts or p.suffix=='.pyc':
                continue
            if name=='journal' and (rel.startswith('mask-rehearsal') or rel=='NEXT.md'):
                continue
            check(p.suffix in EXTENSIONS,'unplanned file: '+rel)
            selected.add(p.relative_to(ROOT).as_posix())
    return selected


def materialize(stage,recipe):
    choice=inputs(recipe)
    locks=integrity.locked_refs(ROOT)
    index={}
    for name in sorted(choice):
        integrity.candidate(name)
        p=ROOT/name
        check(p.resolve()==p and p.is_file(),'missing public file '+name)
        body=p.read_bytes()
        dest=name
        if name in REDACT:
            dest='projections/'+name
            original=body
            body=body.replace(str(ROOT).encode(),b'<LAB>').replace(ROOT.as_posix().encode(),b'<LAB>')
            check(body!=original,'projection policy '+name)
            if name=='roles/field_r11/README.md':
                body=re.sub(rb'\]\((?=[a-zA-Z0-9][^:)]*\))',b'](../../../roles/field_r11/',body)
            index[name]=dict(path=name,sha256=sha(original),why='host-specific path',
                             projection=dest,projection_sha256=sha(body))
        put(stage/dest,body)
    for name,value in sorted(locks.items()):
        check(filehash(ROOT/name)==value,'frozen local evidence changed: '+name)
        if name not in choice:
            index[name]=dict(path=name,sha256=value,why='restricted input or private reconstruction dependency')
    put(stage/'local-only.jsonl',emit(index[k] for k in sorted(index)))
    put(stage/'recipe.json',data(recipe)+b'\n')
    return len(index)


def checksum(folder,review=False):
    items={}
    for name,p in integrity.walk(folder):
        if name=='SHA256SUMS':continue
        integrity.candidate(name)
        check(len(str(p))<=MAX_PATH+35,'path too long')
        memory=p.read_bytes()
        if review:
            integrity.privacy(name,memory)
        items[name]=sha(memory)
    check(len({k.casefold() for k in items})==len(items),'case-ambiguous output')
    put(folder/'SHA256SUMS',''.join(f'{items[k]}  {k}\n' for k in sorted(items)).encode())
    return len(items)


def make_zip(folder,archive):
    with zipfile.ZipFile(archive,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=7) as z:
        for name,p in sorted(integrity.walk(folder)):
            item=zipfile.ZipInfo(name,date_time=(2026,12,27,0,0,0))
            item.compress_type=zipfile.ZIP_DEFLATED
            item.create_system=3
            item.external_attr=0o100644<<16
            z.writestr(item,p.read_bytes())
    return filehash(archive)


def unpack(archive,folder):
    check(not folder.exists(),'fresh destination required')
    folder.mkdir()
    with zipfile.ZipFile(archive) as z:
        names=set()
        total=0
        check(len(z.infolist())<=30000,'member cap')
        for item in z.infolist():
            name=integrity.candidate(item.filename)
            target=folder/name
            check(target.resolve().is_relative_to(folder) and target.resolve()==target and len(str(target))<249,
                  'unpack target')
            check(not stat.S_ISLNK(item.external_attr>>16) and not item.is_dir() and not (item.flag_bits&1)
                  and name.casefold() not in names,'unpack aliases or encrypted entries')
            names.add(name.casefold())
            total+=item.file_size
            check(total<800_000_000 and item.file_size<200_000_000,'unexpected package size')
            put(target,z.read(item))
    return len(names),total


def verify_here(clean,local=True,tests=True):
    args=[sys.executable,'-I','-B','-S','-X','utf8','verify.py']
    if tests:args.append('--tests')
    if local:args+=['--local',ROOT]
    begin=time.monotonic_ns()
    run=subprocess.run(args,cwd=clean,stdin=subprocess.DEVNULL,capture_output=True,timeout=2400)
    if run.returncode:
        print(run.stdout.decode('utf8','replace')[-1250:])
        print(run.stderr.decode('utf8','replace')[-1500:])
        raise RuntimeError('unverified extraction; do not deliver')
    result=run.stdout.decode('utf8').replace('\r\n','\n')
    check('PASS offline' in result and (not local or 'PASS LOCAL' in result),'incomplete verification')
    return dict(command='py -3.12 -IBS -X utf8 verify.py'+(' --tests' if tests else '')+
                        (' --local <LAB>' if local else ''),exit=run.returncode,output=result.splitlines(),
                stderr_sha256=sha(run.stderr),duration_ms=(time.monotonic_ns()-begin)//10**6)


def make(tag,recipe,no_tests=False):
    clean_name(tag)
    dest=ROOT/'dist'/tag
    stage=dest/'stage'
    clean=dest/'unpacked'
    check(dest.parent.is_dir() and dest.resolve()==dest and not dest.exists(),'existing delivery root')
    stage.mkdir(parents=True)
    n=materialize(stage,recipe)
    print('staged',n,'local references',flush=True)
    integrity.verify_refs(stage)
    integrity.guard(stage,recipe['kind'])
    files,view=book.build(stage,recipe)
    if recipe['kind']!='rehearsal':
        import narrative
        narrative.add(stage,recipe,files,view)
    for k,b in files.items():
        put(stage/integrity.candidate(k),b)
    put(stage/'derived.json',data({k:sha(v) for k,v in files.items()})+b'\n')
    print('manifest',checksum(stage,True),'and',len(files),'regenerated',flush=True)
    basename='Continuum-3.0-Accumulation-CA3-1227-partial' if recipe['kind']=='delivery' else 'working-'+tag
    archive=dest/(basename+'.zip')
    hashed=make_zip(stage,archive)
    print('zip',archive.name,archive.stat().st_size,hashed,flush=True)
    put(dest/(archive.name+'.sha256'),(hashed+'  '+archive.name+'\n').encode())
    ct,total=unpack(archive,clean)
    report=verify_here(clean,local=True,tests=not no_tests)
    check(filehash(archive)==hashed and filehash(clean/'SHA256SUMS')==filehash(stage/'SHA256SUMS'),'drift')
    receipt=dict(package=archive.name,kind=recipe['kind'],sha256=hashed,size_bytes=archive.stat().st_size,
              clean_destination_new=True,extracted=ct,unpacked_bytes=total,manifest_sha256=filehash(clean/'SHA256SUMS'),
              start_source='zip bytes only; no original checkout for --tests; --local adds checks against lab',
              utc=dt.datetime.now(dt.timezone.utc).isoformat(),verification=report)
    put(dest/(basename+'.unpack.json'),json.dumps(receipt,indent=2,ensure_ascii=False).encode()+b'\n')
    print('PASS verified',ct,total,'bytes; time',report['duration_ms'],'ms',flush=True)


if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('tag')
    a.add_argument('--config',type=Path)
    a.add_argument('--skip-tests',action='store_true',help='only for non-deliverable dry rehearsal')
    opt=a.parse_args()
    default=dict(lab='CA3-1227',kind='rehearsal',measured=['cal1','ref1'],panels=[],omitted={})
    recipe=load(opt.config) if opt.config else default
    check(not opt.skip_tests or recipe['kind']=='rehearsal','tests required')
    make(opt.tag,recipe,opt.skip_tests)
