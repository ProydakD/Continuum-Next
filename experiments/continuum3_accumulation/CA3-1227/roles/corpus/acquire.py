"""Read-only public repository acquisition. Only the default Git branch, no tags."""
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from common import GIT, PRIVATE, FAMILIES, ENV, GIT_CMD, git, get, save, subprocess, utc, json


def space():
    return sum(f.stat().st_size for f in PRIVATE.rglob('*') if f.is_file())


def acquire(key):
    repo = FAMILIES[key][0]
    dest = GIT/(key+'.git')
    stamp = PRIVATE/(key+'.git.json')
    if stamp.exists() and json.loads(stamp.read_bytes()).get('head'):
        return
    if dest.exists() and not stamp.exists():
        raise RuntimeError(f'{key}: bare acquisition active or incomplete; wait for its receipt, do not inspect a partial clone')
    rec = dict(project=key,repo=repo,started=utc())
    url='https://github.com/'+repo+'.git'
    if not dest.exists():
        p = subprocess.Popen([*GIT_CMD,'clone','--bare','--single-branch','--no-tags','--quiet',
             '--template=',url,str(dest)],cwd=PRIVATE,env=ENV,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        while p.poll() is None:
            time.sleep(2)
            if space()>7_000_000_000:
                p.kill()
                rec['error']='size cap'
                break
        out,err = p.communicate()
        if p.returncode:
            rec.setdefault('error',err.decode('utf-8','replace')[:300])
    if not rec.get('error'):
        rec['branch']=git(key,'symbolic-ref','HEAD').decode().strip()
        rec['head']=git(key,'rev-parse','HEAD').decode().strip()
        rec['shallow']=git(key,'rev-parse','--is-shallow-repository').decode().strip()
        rec['roots']=git(key,'rev-list','--max-parents=0',rec['head']).decode().splitlines()
        rec['default_branch_commits']=int(git(key,'rev-list','--count','--first-parent',rec['head']))
        try:
            api=json.loads(get('https://api.github.com/repos/'+repo))
            rec['github']={f:api[f] for f in ['id','full_name','fork','default_branch']}
            rec['github']['license']=(api.get('license') or {}).get('spdx_id')
        except Exception as e:
            rec['metadata_error']=str(e)[:100]
    rec['ended']=utc()
    save(stamp,rec)
    print(key,rec.get('error') or rec['head'],rec.get('metadata_error',''),flush=True)


if __name__=='__main__':
    GIT.mkdir(parents=True,exist_ok=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(acquire,sys.argv[1:] or FAMILIES))
    print('bytes:',space(),flush=True)
