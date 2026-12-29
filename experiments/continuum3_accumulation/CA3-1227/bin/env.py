from pathlib import Path
import sys,subprocess,platform,shutil
sys.path.insert(0,'lab')
import actions,controls,dmemory,box
from plan import cases_for
from transport import binary
from common import save,filehash,check,load,BASELINE
from collections import Counter

def info(p):
    script='import importlib.metadata as m,json,sys; print(json.dumps({"python":sys.version.split()[0],"packages":{d.name:d.version for d in m.distributions()}}))'
    return __import__('json').loads(subprocess.check_output([p,'-I','-B','-c',script]))
def cli(*cmd):
    return subprocess.check_output(cmd).decode().strip()

def main():
    report={'base':cli('git','-C','base','rev-parse','HEAD'),'product':cli('git','-C','base','rev-parse','HEAD:continuum_next'),
            'client':cli(binary(),'--version'),'client_sha':filehash(binary()),'python':sys.version.split()[0],
            'os':platform.platform(),'engine':box.IMAGE,'docker':cli('docker','version','--format','{{.Server.Version}}'),
            'c':info('work/cenv/Scripts/python.exe'),'d':info('work/denv/Scripts/python.exe'),'minilm':controls.WEIGHTS}
    print(report['client'], report['os'],report['base'])
    check(report['base']==BASELINE,'revision')
    for role,filename in [('runner','ledger.py'),('continuum','dmemory.py'),('controls','controls.py')]:
        check(filehash(Path('lab')/filename)==filehash(Path('roles')/role/filename),'adapter drift')
    for mode in ('warmup','refusal','dev'):
        print(mode,len(cases_for(mode)))
    for key,pkg,v in [('c','mempalace','3.12.0'),('c','chromadb','1.5.9'),('c','tokenizers','0.22.2'),
                      ('d','continuum-next','2.7.4'),('d','mcp','2.3.0')]:
        check(report[key]['packages'][pkg]==v,'version drift '+pkg)
    dest=Path('reg/versions.json')
    if dest.exists():check(load(dest)==report,'version drift')
    else:save(dest,report)
    for k in ('c','d'):
        lines=[f'{pkg}=={ver}' for pkg,ver in sorted(report[k]['packages'].items()) if pkg!='continuum-next']
        p=Path('reg')/(k+'-requirements.txt')
        if not p.exists():p.write_bytes(('\n'.join(lines)+'\n').encode())
if __name__=='__main__':main()
