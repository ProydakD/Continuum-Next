"""Run outside checkout: python -I -B -X utf8 accept.py SCRATCH BASE KIT WHEEL EXAMPLE [--recheck SHA256]."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

q, base, kit, wheel, example = [Path(p).resolve() for p in sys.argv[1:6]]
home = Path(__file__).resolve().parent
reference = base / "artifacts/cn-270/continuum_next-2.7.0-py3-none-any.whl"
def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
assert digest(home / 'expect.ru.md') == 'ad27db6a107f267d9d566f5eca52999314391a59adbc212254215597d964b104'
recheck = '--recheck' in sys.argv
expected = sys.argv[sys.argv.index('--recheck')+1] if recheck else '4a227eb80250cb07536a7900edd0c31f30c25c8c96c54f58c1202552e6a2de5a'
assert digest(wheel) == expected
assert digest(home / 'matrix.py') == 'c2445f6d82de258c7030a954293ca84f5b4c43053d7a9b7ddb18db781ae23197'
assert digest(home / 'no_policy.py') == '777f78ce4624fe5b7c733315ea09ebed71f387918008450d2c0c68a9914c2573'
assert digest(reference) == 'be0568976ed317eab508098385e583b6dd50b80367e722d7e2d648827c283168'
bootstrap = "--matrix-only" not in sys.argv
q.mkdir(exist_ok=True)
tmp = q / "scratch"
tmp.mkdir(exist_ok=True)
os.environ.update(TEMP=str(tmp), TMP=str(tmp), TMPDIR=str(tmp), PYTHONDONTWRITEBYTECODE="1",
                  UV_OFFLINE="1", UV_PYTHON_DOWNLOADS="never", PYTHONUTF8="1")
for key in list(os.environ):
    if key.startswith("CONTINUUM_"):
        del os.environ[key]
envs = [q / x for x in ('ref', 'env')]
exe0, exe1 = [e / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python') for e in envs]
def anon(value):
    for path, label in ((q,'$Q'), (home,'$QA'), (base,'$BASE'), (kit,'$KIT'), (wheel,'$WHEEL'),
                        (example, '$EXAMPLE'), (Path(sys._base_executable), '$PYTHON'), (Path.home(), '$HOME')):
        for sep in ('\\','/', '\\\\'):
            value = re.sub(re.escape(str(path).replace(os.sep, sep)), lambda m:label, value, flags=re.I)
    return value.replace('\r\n','\n')
def save(target, value):
    target.write_text(anon(value),encoding='utf-8', newline='\n')
logs = home / ("recheck" if recheck else "logs")
logs.mkdir(exist_ok=True)
def run(name, *cmd, cwd=q, fail=True):
    args = list(map(str,cmd))
    result = subprocess.run(args,cwd=cwd,stdout=subprocess.PIPE, stderr=subprocess.PIPE,timeout=420)
    for k in ('stdout','stderr'):
        save(logs / (name+'.'+k), getattr(result,k).decode('utf-8','replace'))
    rec = dict(cwd=anon(str(cwd)),args=list(map(anon,args)), exit=result.returncode)
    save(logs / (name+'.json'),json.dumps(rec,ensure_ascii=False,indent=2)+'\n')
    print(name, result.returncode, flush=True)
    if fail:
        result.check_returncode()
    return result.returncode

opts = ('-I', '-B', '-X', 'utf8')
if bootstrap:
    save(logs / "checksums.json", json.dumps({anon(str(f)):digest(f) for f in [wheel, reference,
         example, home/'expect.ru.md', home/'matrix.py', home/'no_policy.py', kit/'check_271.py', kit/'check_compat.py']}, indent=2)+'\n')
    run('uv', 'uv','--version')
    for tag, dest, whl, exe in zip(('old','new'), envs, (reference, wheel), (exe0,exe1)):
        run(tag+'-create','uv','venv','--offline','--python',sys._base_executable,dest)
        run(tag+'-install','uv','pip','install','--offline','--python',exe,
            str(whl)+'[ast,mcp,pilot]','httpx==0.28.1')
        run(tag+'-packages','uv','pip','list','--offline','--python',exe)
        run(tag+'-import',exe,*opts,'-c',
            "import sys, platform, pathlib, importlib.metadata as m, continuum_next as cn; "
            "print(platform.platform(),sys.version); print(cn.__file__,cn.__version__,m.version('continuum-next')); "
            "assert pathlib.Path(cn.__file__).is_relative_to(pathlib.Path(sys.prefix)); "
            "assert cn.__version__==m.version('continuum-next')==sys.argv[1]",'2.7.0' if tag=='old' else '2.7.1')
    tree = q / "unpacked"
    with zipfile.ZipFile(wheel) as f:
        f.extractall(tree)
    (tree / "examples").mkdir()
    shutil.copyfile(example,tree / 'examples/planning_session.py')
    for phase, exe, src, version in [('before',exe0,base,'2.7.0'),('after',exe1,tree,'2.7.1')]:
        run('probe-'+phase,exe,*opts,kit/'check_271.py','--repo','.', '--stage',phase,cwd=src)
        run('compat-'+phase,exe,*opts,kit/'check_compat.py','--repo','.', '--expect',version,
            *(['--wheel',wheel] if phase=='after' else []),cwd=base)
if '--setup-only' in sys.argv:
    raise SystemExit(0)

cases = q / 'runs'
cases.mkdir()
for name, exe in [('seed',exe0), ('legacy',exe0), ('candidate', exe1), ('restore',exe0)]:
    run(name, exe,*opts,home/'matrix.py',name,cases,cwd=cases)
run('no-policy-baseline',exe0,*opts,home/'no_policy.py','seed',q/'control')
code=run('no-policy-candidate',exe1,*opts,home/'no_policy.py','compare',q/'control',fail=False)
raise SystemExit(code)
