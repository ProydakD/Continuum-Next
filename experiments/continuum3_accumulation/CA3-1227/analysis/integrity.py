"""Переносимая целостность описи, публичная часть привязок и закрытые следы локальной лаборатории."""
from collections import Counter
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys
import unicodedata
from facts import check, digest, emit, filehash, load, parse, rows, sha, uniq

EXCLUDED = ('private','raw','work','base','.git','__pycache__')
SHA_RE = re.compile('[0-9a-f]{64}')
RUNS = ('cal1','ref1','dev1','hist02','hist05')
PRIVACY = [
    rb'(?i)[a-z]:[\\/]+(?:users|documents and settings)[\\/]+',
    rb'(?i)/(?:users|home)/[a-z0-9_-]+/',
    rb'\b(?:sk-[a-zA-Z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{25,}|github_pat_\w{30,}|AKIA[A-Z0-9]{16})',
    rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----',
    rb'(?i)bearer [a-z0-9:_.+/=-]{18,}',
    rb'(?i)\b(?:https?|ssh)://[^@\s:/]{1,120}:[^@\s/]{1,180}@',
    rb'(?i)(?<![\w/.-])[\w+.-]{2,64}@[\w.-]{2,100}\.[a-z]{2,18}(?!\w)',
]


def rel(name):
    check(isinstance(name,str) and name and name==PurePosixPath(name).as_posix() and
          not name.startswith('/') and '\\' not in name and ':' not in name and
          unicodedata.normalize('NFC',name)==name and not re.search(r'[\x00-\x1f]',name) and
          all(v not in ('.','..') and v==v.rstrip(' .') for v in name.split('/')), 'unsafe relative path')
    return name


def candidate(name):
    rel(name)
    parts=name.lower().split('/')
    check(parts[0] not in EXCLUDED and not set(parts).intersection(('.git','__pycache__','.venv')) and
          not any(p.startswith('.env') or p.endswith(('.db','.sqlite','.sqlite3','.wal','.pyc','.zip','.pem','.key'))
                  for p in parts), 'private or generated path in package')
    return name


def privacy(name,body):
    candidate(name)
    check(b'\0' not in body, 'binary file: '+name)
    body.decode('utf-8')
    for i,pattern in enumerate(PRIVACY):
        # Дорогую проверку адреса запускаем только на строках с @.
        if i in (5,6) and b'@' not in body:
            continue
        check(not re.search(pattern,body),'privacy review required '+name+' rule '+str(i))


def walk(root):
    for p in root.rglob('*'):
        check(not p.is_symlink() and not p.is_junction(),'link in package')
        if not p.is_dir():
            check(p.is_file(),'non-file in package')
            yield p.relative_to(root).as_posix(),p


def sums(root,manifest='SHA256SUMS',full=True):
    entries={}
    for s in (root/manifest).read_text('utf8').splitlines():
        h,sep,k=s.partition('  ')
        check(sep and SHA_RE.fullmatch(h) and k not in entries and k!=manifest,'manifest format')
        entries[rel(k)]=h
    check(entries and len({k.casefold() for k in entries})==len(entries),'manifest aliases')
    actual={}
    for k,p in walk(root):
        if k!=manifest and (full or k in entries):
            actual[k]=filehash(p)
    # Only the host path in r11's report was projected. Count the original SHA,
    # never the redacted content, against the independent role's inventory.
    if root.name=='field_r11' and 'README.md' not in actual:
        lab=root.parent.parent
        name='roles/field_r11/README.md'
        entry=uniq(rows(lab/'local-only.jsonl'),'path')[name]
        original=load(lab/'journal/reserve-tech-result.json')['frozen_files'][name]
        check(entry['sha256']==original and entry['projection']=='projections/'+name and
              filehash(lab/entry['projection'])==entry['projection_sha256'],'r11 report projection')
        actual['README.md']=original
    check(entries==actual, 'manifest mismatch '+str(sorted(set(entries)^set(actual))[:4])+
          ' / changed: '+str([k for k in entries.keys()&actual.keys() if entries[k]!=actual[k]][:4]))
    return len(entries)


def locked_refs(root):
    refs={}
    def add(name,h):
        rel(name)
        check(SHA_RE.fullmatch(h) and refs.get(name,h)==h,'conflicting frozen versions: '+name)
        refs[name]=h
    for run in RUNS+(('fresh02',) if (root/'journal/freeze-fresh02.json').exists() else ()):
        protocol=load(root/'reg'/run/'protocol.json')
        for k,h in protocol['inputs'].items():
            add(k,h)
        for k,h in protocol.get('local',{}).items():
            add(f'private/locked-{run}/'+k,h)
    for f in (root/'journal').glob('*.json'):
        if f.stem.startswith('freeze-'):
            continue
        for k,h in load(f).get('frozen_files',{}).items():
            if f.name=='w4-qualification.json' and k=='analysis/facts.py':
                check(h=='57046da68e81df40144a4758e8808a816d1c720f2c099c4f9f23cb6fd36fa3bc',
                      'changed counters at original qualification')
                # Оригинал отдельно от последующей версии учёта: см. reg/recovery104.md.
                add('evidence/facts-at-gate.py',h)
            elif f.name=='counter104-projection.json' and k in ('analysis/facts.py','analysis/recovery.py'):
                add('evidence/'+Path(k).stem+'-at104.py',h)
            else:
                add(k.replace('\\','/'),h)
    return refs


def verify_refs(root):
    refs=locked_refs(root)
    extras=uniq(rows(root/'local-only.jsonl'),'path')
    validated=set()
    for name,h in refs.items():
        path=root/name
        if path.exists():
            check(name not in extras and path.is_file() and filehash(path)==h,'altered frozen input '+name)
        else:
            check(name in extras and extras[name]['sha256']==h, 'missing local reference '+name)
            validated.add(name)
    for name,record in extras.items():
        rel(name)
        check(record.get('why') and SHA_RE.fullmatch(record['sha256']) and not (root/name).exists(),
              'invalid index or local material leaked')
        if record.get('projection'):
            dest=root/candidate(record['projection'])
            check(filehash(dest)==record['projection_sha256'],'projection changed')
    check(len(validated)<=len(extras), 'bad indexes')
    return dict(bound=len(refs),local_bound=len(validated),local_refs=len(extras))


def guard(root,kind):
    before=load(root/'evidence/before.json')
    versions=load(root/'reg/versions.json')
    check(before['head']==versions['base']=='61f13c2b3430949ed0e5b94a2bad0f78268cba32'
          and before['product']==versions['product']=='1db180d455a03c1eb9fd3645ca8481369cf899f3','base')
    check(len(before['trees'])==21 and sum(r[0] for r in before['trees'].values())==15870,'protected set')
    after=root/'evidence/after.json'
    if kind=='delivery' or after.is_file():
        last=load(after)
        for k in ('head','product','branch','trees','status'):
            check(before[k]==last[k], 'protected status changed: '+k)
    check(filehash(root/'evidence/baseline.json')==filehash(root/'kit/results/baseline.json')
          or load(root/'evidence/baseline.json')==load(root/'kit/results/baseline.json'),'archive mismatch')
    ready=(root/'evidence/kit-ready.txt').read_text('utf8').splitlines()
    check(len(ready)>=4 and ready[0]=='PASS files 41' and all(v.startswith('PASS') for v in ready),
          'baseline evidence')
    check('PASS' in (root/'evidence/old-recount.txt').read_text('utf8'), 'old recount')
    rate=load(root/'reg/rates.json')
    check(rate['api_dispatch_enabled'] is False and rate['api_max_usd']==10 and
          (rate['short']['input'],rate['short']['cache_read'],rate['short']['output'])==(8,.4,40),
          'billing controls')
    crisis=load(root/'roles/runner/recovery.synthetic.json')
    check(crisis['duplicate_issues_rejected']==21 and crisis['restarts']==26,'recovery evidence')
    check(len(load(root/'roles/corpus/independence.json')['pairs'])==78,'relatedness review')
    return dict(trees=len(before['trees']),files=sum(r[0] for r in before['trees'].values()),
                checked_after=after.is_file())


def local(root,lab,recipe):
    """Читает байты только из доверенной исходной лаборатории. Не открывает живые БД."""
    check(root.resolve()!=lab.resolve() and (lab/'raw').is_dir() and (lab/'private').is_dir(),'local lab')
    for entry in rows(root/'local-only.jsonl'):
        f=lab/rel(entry['path'])
        check(f.resolve().is_relative_to(lab) and filehash(f)==entry['sha256'],'local reference: '+entry['path'])
    count=0
    profiles=0
    files=0
    for run in recipe['measured']:
        case=lab/'raw'/run
        if run=='hist05':
            edits=uniq(rows(root/'export'/run/'similarity.jsonl'))
        plan=uniq(rows(root/'reg'/run/'plan.jsonl'))
        prefix=rows(root/'export'/run/'primary.jsonl')
        sealed=rows(root/'export'/run/'sealed.jsonl')
        lab_results=uniq(rows(case/'sealed.jsonl'))
        check(all(lab_results[x['id']]==x for x in sealed),'changed primary results')
        for row in prefix:
            rid=row['id']
            folder=case/'packets'/rid[:20]
            check(folder.resolve()==folder and row['source']==folder.relative_to(lab).as_posix(),'packet location')
            record=load(folder/'response.json')
            check(row['response_sha256']==digest(record) and record['assignment']==rid and
                  record['artifacts']==row['artifacts'],'first assignment bytes')
            for name,value in row['artifacts'].items():
                f=folder/rel(name)
                check(f.parent==folder and f.resolve()==f and filehash(f)==value,'primary artifact mismatch')
                files+=1
            if run=='hist05':
                actual={k:sha(v.encode()) for k,v in load(folder/'changes.json').items()}
                check(actual==edits[rid]['touched'],'different JS patch')
            if (folder/'verdict.json').exists():
                result=load(folder/'verdict.json')
                check(result['first']==row['response_sha256'] and
                      digest(result['verdict'])==row['judgment']['judgment_sha256'],'verdict drift')
            p=plan[rid]
            if p['arm']!='A' and not p['slot']:
                original=case/'profiles'/rid[:20]
                check(original.resolve()==original,'profile link')
                from common import physical
                check(sha(physical(original))==row['physical_after'],'first immutable profile')
                profiles+=1
            count+=1
    import retention, basis, reserve
    samples=sum(retention.verify_local(root,lab,name) for name in retention.HISTORIES)
    standard=[v for v in recipe['measured'] if v!='fresh02']
    observed=sum(basis.verify_local(root,lab,run) for run in standard if run not in ('cal1','ref1'))
    import task_costs,panels,metadata_trace
    panels.local(root,lab)
    import eslpanels
    eslpanels.local(root,lab)
    extra={'task_policy_sessions':sum(task_costs.verify_local(root,lab,name) for name in standard)}
    extra['reserve_source_files']=reserve.local(root,lab)
    import lookup, lookup_local, notebook, supplement, probe_quality
    extra['probe_quality_sources']={name:probe_quality.local(root,lab,name) for name in recipe['measured']
                                    if name in probe_quality.ROLES}
    extra['secondary_sources']={name:supplement.local(root,lab,name) for name in recipe['measured']
                                if name in supplement.ROLES}
    extra['notebook_steps']={name:notebook.local(root,lab,name) for name in recipe['measured'] if name in lookup.LEVEL}
    extra['lookup_calls']={name:lookup_local.local(root,lab,name) for name in recipe['measured']
                           if name in lookup.LEVEL and load(root/'export'/name/'attestation.json')['complete']}
    extra['metadata_sessions']=sum(metadata_trace.local(root,lab,name) for name in standard)
    if 'fresh02' in recipe['measured']:
        from common import physical
        frozen=load(root/'journal/fresh-parents.json')['artifacts']
        for k,r in frozen.items():
            first=lab/'raw/hist02/profiles'/k[:20]
            copy=lab/'raw/fresh02/profiles'/k[:20]
            check(first.resolve()==first and copy.resolve()==copy and physical(first)==physical(copy) and
                  sha(physical(copy))==r['physical_after'],'changed donor copy')
        extra['terminal_profile_copies']=len(frozen)
    if (root/'export/hist02/compatibility-gate.jsonl').is_file():
        import compatibility
        extra['compatibility']=compatibility.local(root,lab)
    if (root/'export/hist02/behavior-checks.jsonl').is_file():
        import anchors
        extra['behavior']=anchors.local(root,lab)
    if 'hist02' in recipe['measured']:
        import cutoffs,recovery,administrative
        import terminal_window,owner_window
        extra['owner_stop']=owner_window.local(root,lab)
        extra['initial_stop']=administrative.local(root,lab)
        extra['terminal_stop']=terminal_window.local(root,lab)
        extra['incident_artifacts']=recovery.local(root,lab)
        extra['patch_views']=cutoffs.local(root,lab)
    if 'dev1' in recipe['measured']:
        import finish_diagnostics
        extra['journal_replays']=finish_diagnostics.verify_local(root,lab)
        if (root/'export/dev1/disputed-behavior.jsonl').is_file():
            import dev_disputes
            extra['disputed_checks']=dev_disputes.local(root,lab)
    if 'hist05' in recipe['measured']:
        import diagnostic_cut,receipt233,last_gap
        extra['engine_history']=last_gap.local(root,lab)
        extra['diagnostic_stop']=diagnostic_cut.local(root,lab)
        extra['diagnostic_incident_artifacts']=receipt233.local(root,lab)
    import clues,verdict_receipts,transmission
    extra['condition_readers']={run:clues.local(root,lab,run)for run in recipe['measured']
                             if run in clues.SERIES and
                             (root/'journal'/('clue-'+clues.SERIES[run][-1]+'-done.json')).is_file()}
    extra['observed_outcomes']={run:verdict_receipts.local(root,lab,run)for run in recipe['measured']
                                if run in verdict_receipts.RUNS}
    extra['transmission_checks']={role:transmission.local(lab,role)
              for role,(run,_) in transmission.ROLES.items() if run in recipe['measured'] and
              (root/'journal'/(role.replace('_','-')+'-done.json')).is_file()}
    return dict(appointments=count,artifacts=files,lab_profiles=profiles,input_maps=samples,D_basis_sessions=observed,**extra)
