"""Чистая проверка CA3-1227. По умолчанию автономно, без клиентских учётных данных, Docker и LLM."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parent
sys.dont_write_bytecode=True


def require(ok, label):
    if not ok:
        raise ValueError(label)


def manifest():
    # До загрузки содержимого пакета -- сверка точного множества файлов.
    stored={}
    for line in (ROOT/'SHA256SUMS').read_text('utf8').splitlines():
        h,sep,k=line.partition('  ')
        require(len(h)==64 and sep and k and k not in stored and k!='SHA256SUMS','invalid SHA256SUMS')
        stored[k]=h
    current={}
    for f in ROOT.rglob('*'):
        require(not f.is_symlink() and not f.is_junction(),'unexpected link')
        if not f.is_dir() and f!=ROOT/'SHA256SUMS':
            require(f.is_file(),'non-file')
            with f.open('rb') as src:
                current[f.relative_to(ROOT).as_posix()]=hashlib.file_digest(src,'sha256').hexdigest()
    bad=[k for k in sorted(set(current)|set(stored)) if current.get(k)!=stored.get(k)]
    require(current and not bad,'file manifest mismatch: '+str(bad[:5]))
    print('PASS SHA256SUMS',len(current),'files',flush=True)


def run(script,*args,base=ROOT,timeout=240):
    control=subprocess.run([sys.executable,'-I','-B','-S','-X','utf8',script,*args],cwd=base,
                           stdin=subprocess.DEVNULL,capture_output=True,timeout=timeout)
    if control.returncode:
        text=(control.stderr or control.stdout)[-1700:].decode('utf8','replace')
        raise ValueError(str(script)+' failed: '+text)
    print('PASS',script,*args,flush=True)


def load_panels():
    from facts import load
    return [p['auditor'] for p in load(ROOT/'recipe.json')['panels']]


def tests():
    run('tests/test_analysis.py')
    run('tests/test_field.py')
    run('tests/test_delivery.py')
    run('tests/test_next_measurement.py')
    run('tests/test_replication.py')
    run('tests/test_diagnostics.py')
    run('tests/test_mechanism.py')
    run('tests/test_panels.py')
    run('tests/test_anchors.py')
    run('tests/test_limits.py')
    run('tests/test_metadata.py')
    run('tests/test_cutoffs.py')
    run('tests/test_recovery.py')
    run('tests/test_recovery165.py')
    run('tests/test_recovery233.py')
    run('tests/test_last_gap.py')
    run('tests/test_esl_recheck.py')
    run('tests/test_js_public.py')
    run('tests/test_js_boundaries.py')
    run('tests/test_chain_summary.py')
    run('tests/test_administrative.py')
    run('tests/test_terminal_window.py')
    run('tests/test_time_membership.py')
    run('tests/test_mask_screen.py')
    run('tests/test_repeat_study.py')
    run('tests/test_diagnostic_cut.py')
    run('tests/test_postcase.py')
    run('tests/test_grid.py')
    run('tests/test_dialects.py')
    run('tests/test_dialect_first.py')
    run('tests/test_reading.py')
    run('tests/test_ordinal.py')
    run('tests/test_clues.py')
    run('tests/test_verdict_receipts.py')
    run('tests/test_owner_window.py')
    run('tests/test_sequences.py')
    run('tests/test_lookup.py')
    run('tests/test_notebook.py')
    run('tests/test_supplement.py')
    run('tests/test_probe_quality.py')
    run('tests/test_fresh.py')
    run('bin/fresh_build.py')
    run('analysis/controls.py')
    run('roles/reserve_2/check_frozen.py')
    run('roles/sensitivity_p02/report.py')
    run('roles/sensitivity_p05/portable.py')
    run('roles/review_probes_p02/portable.py')
    run('roles/review_probes_p05/portable.py')
    if (ROOT/'roles/fresh_p02/SHA256SUMS').is_file():
        run('roles/fresh_p02/portable.py')
    for role in load_panels():
        require(role in ('audit','audit_hist','audit_esl','audit_fresh'),'unknown independent auditor')
        run('audit.py',base=ROOT/'roles'/role,timeout=600)
    run('audit.py','measured',base=ROOT/'roles/depth')
    run('report.py','measured',base=ROOT/'roles/depth')
    # Тесты SQLite создают временную папку work/runner; чистая распаковка не изменяется.
    with tempfile.TemporaryDirectory() as work:
        temporary=Path(work)
        clone=temporary/'roles/depth'
        shutil.copytree(ROOT/'roles/depth',clone)
        (temporary/'private/depth').mkdir(parents=True)
        run('check_audit.py','measured',base=clone)
        target=temporary/'roles/runner'
        target.mkdir(parents=True)
        for f in ('test_ledger.py','ledger.py'):
            shutil.copyfile(ROOT/'roles/runner'/f,target/f)
        (temporary/'work/runner').mkdir(parents=True)
        run('-c',"import sys,runpy;sys.path.insert(0,'.');runpy.run_path('test_ledger.py',run_name='__main__')",
            base=target)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tests',action='store_true',help='также автономные тесты и контроли')
    parser.add_argument('--local',type=Path,help='дополнительно: исходная лаборатория, без вызова моделей')
    args=parser.parse_args()
    require(sys.version_info[:2]==(3,12),'Python 3.12 required')
    local=args.local.resolve() if args.local else None
    os.chdir(ROOT)
    manifest()
    sys.path[0:0]=[str(ROOT/'analysis'),str(ROOT/'lab')]
    import integrity
    import book
    import upkeep
    from facts import load,check,digest
    rec=load('recipe.json')
    print('RUN', rec['kind'], '/', ', '.join(rec['measured']),flush=True)
    for k in ('kit','roles/depth','roles/corpus','roles/reserve_2','roles/adjudicate_r02'):
        print('PASS pinned',k,integrity.sums(ROOT/k))
    if (ROOT/'roles/fresh_p02/SHA256SUMS').is_file():
        print('PASS additional examiner',integrity.sums(ROOT/'roles/fresh_p02'))
    if (ROOT/'journal/freeze-fresh02.json').is_file():
        import freshset
        print('PASS additional registry',len(freshset.registration(ROOT)[1]))
    for folder in ('sensitivity_p02','sensitivity_p05','field_r09','field_r11','review_probes_p02','review_probes_p05'):
        print('PASS secondary evidence',folder,integrity.sums(ROOT/'roles'/folder))
    if 'hist05' in rec['measured'] and (ROOT/'journal/js-contract-closed.json').is_file():
        print('PASS external issue cases',integrity.sums(ROOT/'roles/contract_esl'))
    for role in load_panels():
        print('PASS independent package',role,integrity.sums(ROOT/'roles'/integrity.candidate(role)))
    protected=integrity.guard(ROOT,rec['kind'])
    print('PASS baseline and controls',protected)
    print('PASS binding',integrity.verify_refs(ROOT))
    directory=ROOT/'export/upkeep/clean1'
    check(upkeep.audit(directory)==load(directory/'summary.json'),'service evidence changed')
    print('PASS upkeep and frozen installation')
    outputs,view=book.build(ROOT,rec)
    if rec['kind']!='rehearsal':
        import narrative
        narrative.add(ROOT,rec,outputs,view)
    index=load(ROOT/'derived.json')
    require(set(index)==set(outputs),'derived set mismatch')
    for k,v in sorted(outputs.items()):
        path=ROOT/integrity.rel(k)
        require(hashlib.sha256(v).hexdigest()==index[k] and v==path.read_bytes(),'nonreproducible: '+k)
        if k.endswith('.svg'):
            ET.fromstring(v)
    print('PASS regenerated',len(outputs),'files, digest',digest(index),flush=True)
    print('PASS actual first submissions',len(view['observations']),'role registry',len(view['agents']))
    for name,r in view['reports'].items():
        print('SERIES',name,'sealed',r['sealed'],'main paired steps',r['fully_paired_steps'],'pending',r['awaiting'])
    for suite,recap in view['panels'].items():
        a=recap['automatic']
        print('RECOUNT',suite,a['controlled'],'rows',a['fields'],'cells; raw differences',
              len(a['row_differences']),len(a['summary_differences']),'expert assignments',recap['review']['assignments'])
    if rec['kind']!='rehearsal':
        result=load('DECISIONS.json')
        require(result['overall']=='inconclusive' and result['field_status']=='blocked'
                and not result['release'],'eligibility drift')
        print('DECISION',result['overall'],'| FIELD',result['field_status'],'| NO RELEASE')
    if rec['kind']=='delivery':
        import replication
        print('PASS independent reproduction',replication.verify(ROOT),flush=True)
    if local:
        print('PASS LOCAL',integrity.local(ROOT,local,rec),flush=True)
    if args.tests:
        tests()
        manifest()
    print('PASS offline; no prompts, API calls or updates. Hashes prove consistency, not hidden backend identity.')


if __name__=='__main__':
    main()
