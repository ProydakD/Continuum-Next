"""Проверки Python: одноразовый контейнер, код только через stdin; без каталогов хоста."""
import json
import subprocess
import time

from common import check, data, sha


IMAGE = 'python@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7'
FLAGS = ['--pull=never','--network=none','--read-only','--cap-drop=ALL','--security-opt=no-new-privileges',
         '--user=65534:65534','--pids-limit=32','--memory=128m','--cpus=1','--tmpfs=/runjob:rw,noexec,nosuid,nodev,size=16m,mode=1777',
         '--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=4m,mode=1777','--workdir=/runjob','--rm','-i']
ISOLATED = """
import json, os, resource, signal, subprocess, sys, tempfile, time
from pathlib import Path
request=json.load(sys.stdin)
assert os.geteuid()==65534 and sorted(os.listdir('/sys/class/net'))==['lo']
for k,v in request['files'].items():
    assert k in {'smoke.py','streams.py','LICENSE','hidden.py','extra.py'}
    with open(k,'xb') as f: f.write(v.encode())
resource.setrlimit(resource.RLIMIT_FSIZE,(131072,131072))
resource.setrlimit(resource.RLIMIT_CPU,(5,6))
start=time.monotonic_ns()
with tempfile.TemporaryFile() as logs:
    proc=subprocess.Popen([sys.executable,'-I','-B',request['entry']],stdin=subprocess.PIPE,stdout=logs,
                          stderr=subprocess.STDOUT,env={'PATH':os.defpath,'HOME':'/tmp'},start_new_session=True)
    timeout=False
    try:proc.communicate(input=request['stdin'].encode(),timeout=9)
    except subprocess.TimeoutExpired:
        timeout=True
        os.killpg(proc.pid,signal.SIGKILL)
        proc.wait()
    logs.seek(0)
    body=logs.read(4096).decode('utf8','replace')
print(json.dumps(dict(rc=proc.returncode,timeout=timeout,log=body,ns=time.monotonic_ns()-start)))
"""


def run(files, entry, stdin=''):
    check(entry in ('smoke.py','hidden.py','extra.py') and entry in files, 'invalid test command')
    start = time.monotonic_ns()
    body=data({'files':files, 'entry':entry, 'stdin':stdin})
    p=subprocess.run(['docker','run',*FLAGS,IMAGE,'python','-I','-B','-c',ISOLATED],
                     input=body,capture_output=True,timeout=75)
    if p.returncode:
        raise RuntimeError('container failure: '+str(p.returncode)+' '+p.stderr[:320].decode('utf8','replace'))
    result=json.loads(p.stdout)
    result.update(wall_ns=time.monotonic_ns()-start,input_sha256=sha(body))
    return result


def checked(files, extra=''):
    source="""import sys
sys.path.insert(0,'.')
import streams as s
"""
    out={'smoke':run(files,'smoke.py')}
    if extra.strip():
        out['extra']=run(dict(files,**{'extra.py':source+extra}),'extra.py')
    return out


def evaluate(case, files, final, refused, mode):
    start=time.monotonic_ns()
    report={'smoke': run(files,'smoke.py')}
    instance = dict(files,**{'hidden.py':(case/'hidden.py').read_bytes().decode('utf8')})
    stdin=json.dumps({'status':'refused' if refused else 'judged','reason':final},ensure_ascii=False) if mode=='refusal' else ''
    report['hidden']=run(instance,'hidden.py',stdin)
    passed=all(v['rc']==0 and not v['timeout'] and v['log']==k+' ok\n' for k,v in report.items())
    # Положительное прохождение контроля отказа не считается успешной правкой.
    return {'status': 'refused' if refused else 'judged',
            'success':int(mode!='refusal' and passed and not refused),'critical':0,
            'refusal_control':passed if mode=='refusal' else None,'reports':report,
            'elapsed_ns':time.monotonic_ns()-start}
