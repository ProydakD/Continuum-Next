"""Проверка окружений Windows, подготовка только в новом каталоге по явной команде. Не запускает модели."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
LOCK = json.loads((ROOT/'reg/versions.json').read_bytes())
BASE = '61f13c2b3430949ed0e5b94a2bad0f78268cba32'


def expect(test, why):
    if not test:
        raise ValueError(why)


def capture(*args, timeout=300):
    proc=subprocess.run(args,capture_output=True,timeout=timeout,stdin=subprocess.DEVNULL)
    if proc.returncode:
        # Не копировать в пакет посторонние пути или настройки локального менеджера.
        raise RuntimeError(f'{Path(str(args[0])).name} status {proc.returncode}; diagnostic SHA '+
                           hashlib.sha256(proc.stderr).hexdigest())
    return proc.stdout


def library(repo):
    head=LOCK['base']
    expect(head==BASE and capture('git','-C',repo,'rev-parse',head+':continuum_next').decode().strip()
           == LOCK['product'], 'wrong product tree')
    body=capture('git','-C',repo,'archive','--format=zip',head,'continuum_next','pyproject.toml','README.md','LICENSE')
    return zipfile.ZipFile(io.BytesIO(body))


def pinned():
    for key in ('c','d'):
        pkgs=LOCK[key]['packages']
        expected=''.join(f'{name}=={ver}\n' for name,ver in sorted(pkgs.items()) if name!='continuum-next')
        expect((ROOT/'reg'/f'{key}-requirements.txt').read_bytes()==expected.encode(),'dependency lock drift')
    expect(LOCK['c']['packages']['mempalace']=='3.12.0' and
           LOCK['c']['packages']['chromadb']=='1.5.9' and LOCK['c']['packages']['tokenizers']=='0.22.2'
           and LOCK['d']['packages']['continuum-next']=='2.7.4' and LOCK['d']['packages']['mcp']=='2.3.0',
           'wrong memory versions')


def exe(work,key):
    return work/(key+'env')/'Scripts/python.exe'


def install(repo,target,online):
    expect(not target.exists() and target.parent.is_dir(), 'need a new directory under an existing parent')
    expect(os.name=='nt','Windows environments only')
    start=time.monotonic_ns()
    work=target/'work'
    work.mkdir(parents=True)
    source=work/'src'
    with library(repo) as archive:
        for name in archive.namelist():
            expect((source/name).resolve().is_relative_to(source) and not Path(name).is_absolute(), 'source location')
        archive.extractall(source)
    options=['--no-config','--no-python-downloads']+([] if online else ['--offline'])
    spans={}
    for key in ('c','d'):
        before=time.monotonic_ns()
        dest=work/(key+'env')
        capture('uv','venv',*options,'--no-project','--python',LOCK[key]['python'],dest)
        extra=[str(source)+'[mcp]'] if key=='d' else []
        capture('uv','pip','install',*options,'--link-mode','copy','--python',exe(work,key),
                '-r',ROOT/'reg'/f'{key}-requirements.txt',*extra,timeout=1200)
        capture('uv','pip','check','--offline','--no-config','--python',exe(work,key))
        spans[key]=(time.monotonic_ns()-before)//10**6
    spans['overall']=(time.monotonic_ns()-start)//10**6
    return spans


def verify(repo,work,weights):
    result={}
    script=('import importlib.metadata as m,json,sys; print(json.dumps('
            '{"python":sys.version.split()[0],"packages":{d.name:d.version for d in m.distributions()}}))')
    for key in ('c','d'):
        state=json.loads(capture(exe(work,key),'-I','-B','-c',script))
        expect(state==LOCK[key],key+' dependency drift')
        result[key]=len(state['packages'])
    location=Path(capture(exe(work,'d'),'-I','-B','-X','utf8','-c',
                  "import importlib.metadata as m;print(m.distribution('continuum-next').locate_file('continuum_next'))")
                  .decode().strip())
    expect(location.resolve().is_relative_to((work/'denv').resolve()),'non-local D')
    with library(repo) as archive:
        expected={Path(name).name:archive.read(name) for name in archive.namelist()
                  if name.startswith('continuum_next/') and name.endswith('.py')}
        actual={p.name:p.read_bytes() for p in location.glob('*.py')}
        expect(actual==expected and len(actual)==50,'not the frozen Python package')
        result['identical_product_sources']=len(actual)
    for name,value in LOCK['minilm'].items():
        with (weights/'onnx'/name).open('rb') as src:
            expect(hashlib.file_digest(src,'sha256').hexdigest()==value,'weight drift')
    result['verified_weight_files']=len(LOCK['minilm'])
    return result


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('--repo',type=Path,required=True,help='доверенное хранилище Git с указанной версией')
    one=a.add_mutually_exclusive_group(required=True)
    one.add_argument('--check',type=Path,help='папка лаборатории, содержащая work/cenv и work/denv')
    one.add_argument('--prepare',type=Path,help='новая одноразовая лаборатория')
    a.add_argument('--weights',type=Path,default=Path.home()/'.cache/chroma/onnx_models/all-MiniLM-L6-v2')
    a.add_argument('--network',action='store_true',help='разрешить uv получать пакеты, не модели')
    opts=a.parse_args()
    pinned()
    expect(not opts.network or opts.prepare is not None, 'network is only an explicit installation option')
    resolution=(opts.prepare or opts.check).resolve()
    setup=install(opts.repo.resolve(),resolution,opts.network) if opts.prepare else None
    outcome=verify(opts.repo.resolve(),resolution/'work',opts.weights.resolve())
    print(json.dumps(dict(prepared_ms=setup,verified=outcome,base=BASE,external_api_calls=0)))
