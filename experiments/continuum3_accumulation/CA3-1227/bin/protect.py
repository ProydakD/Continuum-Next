"""Побайтовая опись только проектных деревьев, без .env, рабочих профилей и .work."""
from pathlib import Path
import hashlib, json, os, subprocess, sys
from datetime import datetime, timezone

root = Path(sys.argv[1]).resolve()
def git(*args):
    return subprocess.check_output(['git', '--no-optional-locks', '-C',str(root),*args]).decode('utf8').strip()
def digest(s):
    return hashlib.sha256(s).hexdigest()
def inv(rel):
    p=root/rel
    if not p.is_dir():
        return [1,digest(p.read_bytes())]
    h=hashlib.sha256()
    n=0
    for d, dirs, names in os.walk(p):
        dirs[:]=sorted(t for t in dirs if t not in ('__pycache__','.git','.venv','.continuum-next'))
        for name in sorted(names):
            f=Path(d)/name
            if name.startswith('.env') or f.is_symlink() or f.suffix=='.pyc': continue
            h.update(f.relative_to(p).as_posix().encode()+b'\0'+hashlib.file_digest(f.open('rb'),'sha256').digest())
            n+=1
    return [n,h.hexdigest()]
t=git('ls-tree','--name-only','HEAD').splitlines()
res={'head':git('rev-parse','HEAD'),'branch':git('branch','--show-current'),
    'trees':{k:inv(k) for k in t},'product':git('rev-parse','HEAD:continuum_next'),
    'status':git('status','--porcelain=v1','--untracked-files=normal').splitlines(),
    'utc':datetime.now(timezone.utc).isoformat()}
target=Path(sys.argv[2])
with target.open('x',encoding='utf-8',newline='\n') as f: json.dump(res,f,ensure_ascii=False,indent=2);f.write('\n')
print(res['head'],res['product'],len(res['trees']),sum(x[0] for x in res['trees'].values()),'files')
if len(sys.argv)>3:
    orig=json.loads(Path(sys.argv[3]).read_bytes())
    diff=[k for k in set(res)|set(orig) if k!='utc' and res.get(k)!=orig.get(k)]
    if diff: sys.exit('drift: '+str(diff))
    print("MATCH")
