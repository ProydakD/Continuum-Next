"""Входная точка только Docker: распаковать пакет в tmpfs, каждый прогон — новый интерпретатор."""
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

os.chdir('/tmp')
bundle = ZipFile(BytesIO(sys.stdin.buffer.read()))
for item in bundle.namelist():
    if item.endswith('.whl'):
        ZipFile(BytesIO(bundle.read(item))).extractall('deps')
    else:
        bundle.extract(item)
jobs = json.loads(Path('jobs.json').read_bytes())
for name, attempt in jobs:
    env = dict(PATH='/usr/local/bin:/usr/bin:/bin', HOME='/tmp', LANG='C.UTF-8',
               PYTHONHASHSEED=str(7100+attempt),
               PYTHONNOUSERSITE='1')
    try:
        proc = subprocess.run([sys.executable,'-s','../judge.py'],cwd=name,env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=16)
        lines=[s for s in proc.stdout.splitlines() if s.startswith(b'CHECK:')]
        verdict=(json.loads(lines[0][6:]) if len(lines)==1 and not proc.returncode
                 else ['process',proc.returncode])
    except subprocess.TimeoutExpired:
        verdict=['timeout']
    print(json.dumps([name,attempt,verdict]),flush=True)
