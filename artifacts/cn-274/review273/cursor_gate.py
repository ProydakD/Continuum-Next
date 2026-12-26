"""Cross-version paging of Store.recommend and JSON CLI.
Default is a regression test (exit 1 for the published 2.7.3).
--reproduce checks the observed defect pattern on the two original wheels.
--candidate FILE takes another wheel or a checkout containing continuum_next.
All writes are to a new temporary directory.
"""
import argparse, collections, hashlib, json, sqlite3, subprocess, sys, tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import cursor_upgrade as fixture

def must(value, message):
    if not value:
        raise RuntimeError(message)

def create(folder, stable):
    import continuum_next
    path = folder / 'profile.db'
    db = continuum_next.Store(path,actor='operator',strict=True)
    if not stable:
        policy=fixture.seed(db)
    else:
        plans = [fixture.plan('scan.a%03d'%i,'other %d'%i,1) for i in range(130)]
        current=fixture.start(db,'current',plans+[fixture.plan('scan.b','B',2),fixture.plan('scan.z','Z',2)])
        entries=[fixture.plan('scan.b','B',2),fixture.plan('alias','B',2),
                 *fixture.reading('scan.b','b','yes'),*fixture.reading('alias','a','no'),
                 fixture.fact('extra','a','contradicts','stage')]
        for k in ('z1','z2'):
            entries.extend([fixture.plan(k,'Z',2), *fixture.reading(k,'b','yes')])
        donor=fixture.start(db,'past',entries)
        links=[dict(task_id=t,experiment=e,method='read.'+m,hit=['yes'],miss=['no'])
               for t,e,m in [(current,'scan.b','b'),(donor,'scan.b','b'),
                             (current,'scan.z','z'),(donor,'z1','z'),(donor,'z2','z')]]
        policy=dict(workspace='lab',task_id=current,scope='service',bindings=links,**fixture.TARGET)
    (folder/'policy.json').write_text(json.dumps(policy),encoding='utf8')
    return policy

def digest(path):
    con=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)
    try: return hashlib.sha256('\n'.join(con.iterdump()).encode()).hexdigest()
    finally: con.close()

def page(folder,source,mode,policy,resume):
    context=[sys.executable,'-I','-S','-B','-X','utf8']
    if mode=='store':
        return json.loads(subprocess.run([*context,str(Path(fixture.__file__).resolve()),'--read',str(source),
                        str(folder/'profile.db')],input=json.dumps(dict(policy=policy,**resume)).encode(),
                        cwd=folder,capture_output=True,check=True).stdout)
    client="import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('continuum_next',run_name='__main__')"
    args=[*context,'-c',client,str(source),'--db','profile.db','--strict','--json','recommend',policy['task_id'],
          '--policy','policy.json','--objective','note_rank','--compare-history','--version','v2','--conditions','bench']
    if resume: args.extend(['--snapshot',resume['snapshot'],'--offset',str(resume['offset'])])
    p=subprocess.run(args,cwd=folder,capture_output=True)
    if p.returncode in (2,3) and b'snapshot' in (p.stderr+p.stdout).lower():
        return dict(error='snapshot',code=p.returncode)
    if p.returncode:
        raise RuntimeError((p.stderr+p.stdout).decode('utf8','replace')[:600])
    obj=json.loads(p.stdout)
    return dict(snapshot=obj['snapshot'],next_offset=obj['next_offset'],recommended=obj['recommended'],
                total=obj['totals']['ranked'], ranked=[row['id'] for row in obj['ranked']])

def run(root, candidate, stable):
    old=root/'artifacts/cn-272/accepted/wheel/continuum_next-2.7.2-py3-none-any.whl'
    must(hashlib.sha256(old.read_bytes()).hexdigest()==
         '59b05fc3922d02ac58be38e0426da4c409baf29576ddc74dda4a97926eafbeb3','base mismatch')
    sys.path.insert(0,str(old))
    with tempfile.TemporaryDirectory() as work:
        folder=Path(work).resolve()
        policy=create(folder,stable)
        expected={'scan.a%03d'%i for i in range(130)}|{'scan.b'}|({'scan.z'} if stable else set())
        before=digest(folder/'profile.db')
        result={}
        for mode in ('store','cli'):
            cases={}
            for name, first, rest in (('base',old,old),('candidate',candidate,candidate),
                                      ('upgrade',old,candidate),('rollback',candidate,old)):
                ids, pages, resume=[], [], {}
                for _ in range(12):
                    item=page(folder,rest if pages else first,mode,policy,resume)
                    if 'error' in item:
                        must(pages and 'snapshot' in item['error'].lower(),item)
                        cases[name]=dict(rejected=True,error=item['error'],pages=pages)
                        break
                    must(item['total']==len(expected),'ranked total')
                    ids.extend(item['ranked'])
                    pages.append({k:item[k] for k in ('snapshot','recommended','next_offset','total')} |
                                 dict(on_page=len(item['ranked'])))
                    if item['next_offset'] is None:
                        counts=collections.Counter(ids)
                        cases[name]=dict(rejected=False,pages=pages,rows=len(ids),unique=len(counts),
                            duplicates=sorted(k for k,n in counts.items() if n>1),missing=sorted(expected-set(ids)),
                            extra=sorted(set(ids)-expected))
                        break
                    must(item['next_offset']>resume.get('offset',0),'non-monotone cursor')
                    resume=dict(offset=item['next_offset'],snapshot=pages[0]['snapshot'])
                else: raise RuntimeError('pagination did not finish')
            for case,key in [('base','scan.z' if stable else 'scan.b'),('candidate','scan.z' if stable else 'scan.a000')]:
                c=cases[case]
                must(not c['rejected'] and c['rows']==len(expected) and not c['duplicates']
                     and not c['missing'] and len(c['pages'])>=2 and not c['extra']
                     and {p['recommended'] for p in c['pages']}=={key}
                     and len({p['snapshot'] for p in c['pages']})==1, (case,c))
            result[mode]=cases
        after=digest(folder/'profile.db')
        must(before==after,'read altered database')
        for k in result['store']:
            for field in ('rejected','pages','duplicates','missing','rows','unique','extra'):
                must(result['store'][k].get(field)==result['cli'][k].get(field),('transport',k,field))
        return dict(logical_db_unchanged=True,**result)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',type=Path,required=True)
    parser.add_argument('--candidate',type=Path)
    parser.add_argument('--reproduce',action='store_true')
    args=parser.parse_args()
    root=args.repo.resolve()
    target=(args.candidate or root/'artifacts/cn-273/accepted/wheel/continuum_next-2.7.3-py3-none-any.whl').resolve(strict=True)
    if args.reproduce:
        must(hashlib.sha256(target.read_bytes()).hexdigest()=='49751b101313822f3d13fba414856cf76796d53bd3323c16955d5b293d94502b','reference wheel required')
    details={k:run(root,target,stable) for k,stable in [('different_winner',False),('same_winner',True)]}
    mixed=[(case,d[mode][case]) for d in details.values() for mode in ('store','cli') for case in ('upgrade','rollback')]
    fixed=all(row['rejected'] for _,row in mixed)
    reproduced=all(not row['rejected'] and len(row['pages'])==2 and row['rows']==row['unique']+1
        and len(row['duplicates'])==len(row['missing'])==1 and not row['extra']
        and row['pages'][0]['snapshot']==row['pages'][1]['snapshot']
        and (row['duplicates'] if case=='upgrade' else row['missing'])==['scan.b'] for case,row in mixed)
    print(json.dumps(dict(candidate=target.name,all_mixed_rejected=fixed,reproduced=reproduced,
                          controls_passed=True,cases=details),indent=2,ensure_ascii=False))
    return int(not (reproduced if args.reproduce else fixed))

if __name__=='__main__': raise SystemExit(main())
