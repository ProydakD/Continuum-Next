"""Helpers for read-only inspection. No worktrees, user Git config, helpers or hooks."""
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import build_opener, ProxyHandler, Request

HERE = Path(__file__).resolve().parent
PRIVATE = HERE.parents[1] / 'private' / 'reserve_2'
PRIOR = HERE.parent / 'corpus'
PRIOR_DATA = PRIVATE.parent / 'corpus'
RULES = json.loads((PRIOR / 'protocol.json').read_bytes())
FAMILIES = json.loads((HERE / 'registration.json').read_bytes())['families']
OLD = RULES['families'] | json.loads((PRIOR / 'reserve.json').read_bytes())['families']
GIT = PRIVATE / 'git'
ENV = {
    'SystemRoot':r'C:\Windows', 'PATH':r'C:\Windows\System32;C:\Program Files\Git\cmd',
    'HOME':str(PRIVATE), 'GIT_CONFIG_GLOBAL':'NUL', 'GIT_CONFIG_NOSYSTEM':'1',
    'GIT_TERMINAL_PROMPT':'0', 'GIT_ALLOW_PROTOCOL':'https',
    'GIT_NO_REPLACE_OBJECTS':'1', 'TEMP':str(PRIVATE), 'TMP':str(PRIVATE),
}
GIT_CMD = ['git','-c','credential.helper=','-c','core.hooksPath=NUL','-c','gc.auto=0',
           '-c','core.attributesFile=NUL','-c','http.sslBackend=schannel']
HTTP = build_opener(ProxyHandler({}))


def run(*cmd, **kwargs):
    return subprocess.run(GIT_CMD + list(cmd), check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=ENV,cwd=PRIVATE,**kwargs).stdout


def git(key, *cmd, **kwargs):
    folder=GIT if key in FAMILIES else PRIOR_DATA/'git'
    assert key in FAMILIES or key in OLD or key=='dev'
    return run('--git-dir='+str(folder/(key+'.git')), *cmd, **kwargs)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def utc():
    return datetime.now(timezone.utc).isoformat()


def encode(obj):
    return json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')+b'\n'


def save(path, obj):
    path.write_bytes(encode(obj))


def lines(path):
    with path.open('rb') as f:
        for record in f:
            yield json.loads(record)


def get(url, limit=1_000_000):
    request = Request(url,headers={'User-Agent':'public-history-research/1.0'})
    with HTTP.open(request,timeout=90) as resp:
        body = resp.read(limit+1)
        if len(body)>limit:
            raise ValueError('oversize')
        return body
