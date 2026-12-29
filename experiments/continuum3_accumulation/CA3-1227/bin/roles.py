from pathlib import Path
import json, sys, datetime as dt, hashlib
root=Path(__file__).resolve().parents[1]
folder=root/'journal'
path=folder/'role-events.jsonl'
rows=[json.loads(s) for s in path.read_bytes().splitlines()] if path.exists() else []
def now(): return dt.datetime.now(dt.timezone.utc).isoformat()
def emit(ev):
    ev['utc']=now()
    ev['parent']=hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
    with path.open('a', encoding='utf8',newline='\n') as f: f.write(json.dumps(ev,sort_keys=True,ensure_ascii=False)+'\n')
def exists(role,kind):
    return any(r['op']==kind and r['role']==role for r in rows)
cmd,*args=sys.argv[1:]
if cmd=='queue':
    wave,*roles=args
    for role in roles:
        assert not exists(role,'queue')
        emit(dict(op='queue',role=role,wave=int(wave),requested_model='gpt-6.3-astra',requested_effort='xhigh',fork_turns='none',observed_model=None,observed_effort=None,configuration_evidence=None))
elif cmd in ('start','finish','failed'):
    role,*info=args
    assert exists(role,'queue') and not exists(role,cmd)
    emit(dict(op=cmd, role=role, value=' '.join(info)))
elif cmd=='list':
    for r in rows: print(r['utc'],r['op'],r['role'],r.get('value',''))
else: raise SystemExit(2)
