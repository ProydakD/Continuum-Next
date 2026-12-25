"""Independent wheel QA on synthetic profiles. Run via accept.py."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time

from continuum_next import __version__, ConflictError, Store

phase, directory = sys.argv[1:]
ROOT = Path(directory).resolve()
CLI = Path(sys.executable).with_name("continuum-next.exe" if sys.platform=="win32" else "continuum-next")
TARGET = dict(version="r9", conditions="isolated_ports")
SCOPE = "qa.ports"
OBJECTIVES = ("score", "one_probe", "note_rank")
H = ("jade", "lime", "plum")
SENTINEL = "QA_NON_EXPORT_ОРИГИНАЛ"
F1 = "conflicting_observations"

def canon(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def log(name, **details):
    print(canon(dict(case=name, **details)).decode(), flush=True)

def reject(kind, call, *args, **kwargs):
    try:
        call(*args, **kwargs)
    except kind as exc:
        return f"{type(exc).__name__}: {exc}"
    raise AssertionError(("expected rejection",kind,call))

def plan(key, h, cost, order=H, *, text=None, conditions=None):
    return dict(kind="experiment", id=key, text=text or SENTINEL+key, seconds=2, cost=cost, risk=1,
                hypotheses=list(order), outcomes=[
                    dict(id="on", excludes=[k for k in order if k != h]),
                    dict(id="off", excludes=[h]),
                    dict(id="lit", excludes=[k for k in reversed(order) if k != h])],
                version=TARGET['version'], conditions=conditions or TARGET['conditions'])

def plans(identical=False):
    return [plan("j", "jade", 1),plan("l", "lime", 3),
            plan("p","plum",5,("plum","jade","lime"),text=SENTINEL+"j" if identical else None),
            plan("p2","plum",7,("lime","plum","jade"))]

def start(db, label, rows, guard=False, lease=7200):
    uid = db.create_task(label, "Прочитать порт", "Замер", version=TARGET['version'],
                         required_conclusions=["plum"] if guard else None)["id"]
    db.claim_task(uid, expected_revision=1, lease_seconds=lease)
    claims = [dict(kind="claim",id=h,text=SENTINEL+h,scope=SCOPE) for h in H]
    record(db,uid,claims+rows)
    return uid

def record(db, uid, rows, rev=None):
    live = rev if rev is not None else db.get_task(uid)['revision']
    return db.checkpoint_task(uid,"Read","Saved",entries=rows,expected_revision=live,release=False)['revision']

def read(key, label, source, tag, *, claim=None, stance="supports", order=H,
         conditions=None, sample=None):
    env = conditions or TARGET['conditions']
    hypothesis = claim or ("plum" if label in ("on","lit") else "jade")
    proof = dict(kind="evidence",id="ev."+tag, source=source, claim=hypothesis, text=SENTINEL,
                 stance=stance, project_version=TARGET['version'],conditions=env)
    if sample is None:
        proof.update(version="unit-99")
    else:
        proof.update(sha256=sha(sample))
    event = dict(kind="attempt",id="at."+tag,experiment=key,source=source,text=SENTINEL,
                 evidence_id=proof["id"], hypotheses=list(order),status="observed",cost=1,seconds=1,
                 result=label,outcome=label,retry_when="Next cycle",version=TARGET['version'],conditions=env)
    return [proof,event]

def sample(path, row, name, tag):
    value = (path/name).read_bytes()
    assert value in (b"ON", b"OFF")
    return read(row['id'], value.decode().lower(), name, tag, claim=name,order=row['hypotheses'],
                stance="supports" if value==b"ON" else "contradicts",sample=value)

def failed(key, tag):
    event = read(key,"on","timeout."+tag,tag)[1]
    event.update(status="failed",result="timeout")
    del event['evidence_id'], event['outcome']
    return event

def policy(uid,*others, methods=None, confirm=False):
    methods = methods if methods is not None else dict(j="J",l="L",p="P",p2="P")
    p = dict(workspace="lab",scope=SCOPE,task_id=uid,**TARGET,
             bindings=[dict(task_id=k,experiment=e,method=m,hit=["on","lit"],miss=["off"])
                       for k in (uid,*others) for e,m in methods.items()])
    if confirm:
        p["confirmations"]=[dict(experiment=e,hypothesis="plum",outcome="on") for e in ("p2","p")]
    return p

def ask(db, uid, binding=None, objective="note_rank", **kw):
    return db.recommend(uid, **TARGET, policy=binding, objective=objective, **kw)

def estimates(answer):
    return {r['id']:r.get('estimate') for r in answer['ranked']}

def repeats(answer):
    return sorted(r["id"] for r in answer["skipped"] if "already_attempted" in r['reasons'])

def project(answer):
    return dict(recommended=answer['recommended'], reason=answer.get("reason"),
                remaining=answer["remaining_hypotheses"], estimates=estimates(answer), repeats=repeats(answer),
                observations=[[r['attempt'],r['used'],r['reason']] for r in answer.get("observations",[])],
                ranked={r['id']:r.get('hypotheses') for r in answer["ranked"]})

def snapshot(path):
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)) as con:
        schema = con.execute("select * from sqlite_master order by type,name").fetchall()
        tables = {name:con.execute('select count(*) from "' + name + '"').fetchone()[0]
                  for name, in con.execute("select name from sqlite_master where type='table'")}
        return dict(schema_sha256=sha(canon(schema)), dump_sha256=sha('\n'.join(con.iterdump()).encode()),
                    counts=tables,user_version=con.execute("pragma user_version").fetchone()[0])

def client(place, watch=False, create=True):
    return Store(place / "profile.db",actor="qa_ports",watch=place/"watch.json" if watch else None,create=create)

def mixed():
    return (read("p","on","s1","one")+read("p2","lit","s2","two")+
            read("p2","off","s3","other"))

def profile_seed():
    place = ROOT / 'seed'
    place.mkdir()
    db = client(place)
    cur = start(db, 'main', plans())
    donor = start(db, 'donor', plans())
    record(db, donor, mixed())
    j,l,_,_ = plans(True)
    direct = start(db, 'direct', plans(True),guard=True)
    for h,v in zip(H,[b'OFF',b'OFF',b'ON']):
        (place/h).write_bytes(v)
    record(db, direct,sample(place,j,'jade','nj')+sample(place,l,'lime','nl'))
    ordinary = start(db,'ordinary',plans(True))
    record(db, ordinary,sample(place,j,'jade','nj'))
    solo = start(db, 'solo', plans())
    record(db, solo,sample(place,j,'jade','nj')+sample(place,l,'lime','nl'))
    info = dict(cur=cur,donor=donor,direct=direct,ordinary=ordinary,solo=solo)
    assert db.audit()
    path = place / 'profile.db'
    info.update(snapshot=snapshot(path))
    backup = ROOT / "sealed.db"
    with closing(sqlite3.connect(path)) as src, closing(sqlite3.connect(backup)) as dst:
        src.backup(dst)
    info.update(backup=sha(backup.read_bytes()))
    assert info['snapshot'] == snapshot(backup)
    (ROOT / 'seed.json').write_bytes(canon(info))
    log("profile-270",sha256=info['backup'],snapshot=info['snapshot'])

def profile():
    meta=json.loads((ROOT/'seed.json').read_bytes())
    backup=ROOT/'sealed.db'
    assert sha(backup.read_bytes())==meta['backup']
    place=ROOT/phase
    place.mkdir()
    path=place/'profile.db'
    shutil.copyfile(backup,path)
    assert sha(path.read_bytes())==meta['backup']
    db=client(place,create=False)
    assert snapshot(path)==meta['snapshot']
    old={}
    for name in ('cur','donor','ordinary','direct','solo'):
        uid=meta[name]
        for objective in OBJECTIVES:
            for opts in ({},dict(compare_history=True),dict(max_cost=4)):
                key=repr((name,objective,opts))
                old[key]=sha(canon(ask(db,uid,None,objective,**opts)))
        assert db.recommend(uid,**TARGET)==ask(db,uid,None,"score")
    uid=meta["cur"]
    donor=meta["donor"]
    f1=project(ask(db,uid,policy(uid,donor)))
    def direct(name):
        key=meta[name]
        return project(ask(db,key,policy(key,confirm=True),direct_confirmation=True))
    f2=direct("solo")
    f3=direct("direct")
    baseline=ROOT/"legacy.json"
    assert db.audit()
    assert snapshot(path)==meta['snapshot']
    actual=dict(old=old,F1=f1,F2=f2,F3=f3)
    log("profile-"+phase,comparisons=len(old),legacy_digest=sha(canon(old)),F1=f1,F2=f2,F3=f3,
        read_preserved=True,backup=meta["backup"])
    if phase=="legacy":
        baseline.write_bytes(canon(actual))
        assert f1["estimates"]["p"]=="3/5"
        assert not any(f2["ranked"].values())
        assert 'p' in f3["repeats"]
    else:
        before=json.loads(baseline.read_bytes())
        assert old==before['old'],[k for k in old if old[k]!=before['old'][k]]
        if phase=='restore':
            assert actual==before
            log("rollback",restored=True,unchanged_backup=sha(backup.read_bytes())==meta["backup"])
        else:
            assert f1["estimates"]["p"]=="1/2" and f1["recommended"]=='j'
            assert all(not u and why==F1 for _,u,why in f1["observations"])
            assert f2["ranked"]==f3["ranked"]=={p['id']:p['hypotheses'] for p in plans()[-2:]}
            assert f3["recommended"]=="p"
            record(db,uid,[failed("p","candidate")])
            reopened=client(place,create=False)
            check=ask(reopened,uid,policy(uid,donor))
            assert repeats(check)==["p","p2"] and reopened.audit()
            after=snapshot(path)
            assert after['schema_sha256']==meta['snapshot']['schema_sha256']
            assert after['counts']['events']==meta['snapshot']['counts']['events']+1
            log('profile-write-reopen',snapshot=after,repeats=repeats(check))
    assert sha(backup.read_bytes())==meta["backup"]


def rewind(*ids):
    return [dict(kind="withdraw",target=k,reason="Invalid reading") for k in ids]

def f1_tests():
    place=ROOT/'f1'
    place.mkdir()
    db=client(place)
    cur=start(db,'Receiver',plans())
    original=db.get_task(cur)

    def history(name, entries, rows=None):
        uid=start(db,name,rows or plans())
        record(db,uid,entries)
        return uid

    bad=history('Conflict',mixed())
    good=history('Positive',read('p','on','unique','direct'))
    opposite=history('Negative',read('p','off','separate','negative'))
    repeat=history('Repeated',read('p2','lit','unique','duplicate'))
    source=history('Same source',read('p2','off','unique','opposite'))
    contradiction=history('Evidence conflict', read('p','on','sc','H')+
                          read('p2','off','sc','M',claim="plum",stance="contradicts"))
    overlap=history("Source conflict",read('p','on','sc','H')+read('p2','off','sc','M'))
    combined=history('Coexist',mixed()+read('j','on','independent','fresh',claim="jade"))
    for objective in OBJECTIVES:
        def query(*donors, **kw):
            return ask(db,cur,policy(cur,*donors),objective,**kw)
        local=ask(db,bad,policy(bad),objective)
        assert not local["recommended"] and local["reason"]==F1,local["reason"]
        blocked=query(bad)
        assert blocked["recommended"]=='j' and not repeats(blocked)
        assert len(blocked["observations"])==3 and set(estimates(blocked).values())=={"1/2"}
        assert all(r["reason"]==F1 and not r['used'] and r['task_id']==bad
                   and r['task_revision']==4 and r['revision']==4 for r in blocked["observations"])
        assert SENTINEL.encode() not in canon(blocked)
        both=query(combined,good)
        assert estimates(both)==dict(j="2/3",l="1/2",p="2/3",p2="2/3")
        compare=query(combined,good,compare_history=True)
        assert compare["observations"]==both["observations"] and compare["ranked"]==both["ranked"]
        assert not compare["history_effect"]["skipped_as_repeat"]
        assert [x['reason'] for x in compare["observations"]]==[F1]*3+['counted']*2
        cross=query(good,opposite)
        assert estimates(cross)['p']=="2/4" and cross["recommended"]=='j'
        rep=query(good,repeat)
        assert estimates(rep)['p']=="2/3" and [r["reason"] for r in rep["observations"]]==["duplicate_source","counted"]
        for conflicting,why in (((good,source),'source_conflict'),((overlap,),'source_conflict'),
                                ((contradiction,),'conflicting_evidence')):
            refused=query(*conflicting)
            assert refused['reason']==why and refused["recommended"] is None
            assert not any(r['used'] for r in refused['observations'])
        log("f1-transfer",objective=objective,local=local["reason"],blocked=project(blocked),mixed=project(compare),
            cross=estimates(cross),dedup=estimates(rep),overlap=['source_conflict','conflicting_evidence'])

    old=ask(db,cur,policy(cur,bad))
    record(db,bad,rewind("at.other","ev.other"))
    err=reject(ValueError,ask,db,cur,policy(cur,bad),snapshot=old["snapshot"])
    back=ask(db,cur,policy(cur,bad))
    assert db.get_task(cur)==original
    assert estimates(back)['p']=="3/4" and back["recommended"]=='p'
    log("f1-withdraw",old_snapshot=err,revision=original["revision"],restored=project(back))
    for mode in ('withdrawn','outdated','environment'):
        first=mixed()[:4]
        rows=plans()+[plan("alt","plum",6,conditions="dry" if mode=="environment" else TARGET["conditions"])]
        third=read('alt','off','wrong','third',conditions=rows[-1]["conditions"])
        extras=[]
        if mode=='withdrawn':
            extras=rewind("ev.third")
        elif mode=='outdated':
            extras=[dict(kind="verification",target="ev.third",verdict="checked",version="unit-100",
                         conditions=TARGET["conditions"],reason="Replaced source")]
        donor=history(mode,first+third+extras,rows)
        bind=policy(cur,donor)
        bind["bindings"].append(dict(task_id=donor,experiment="alt",method="P",hit=["on"],miss=["off"]))
        result=ask(db,cur,bind)
        assert [r["used"] for r in result["observations"]]==[True,True,False],project(result)
        assert estimates(result)['p']=="3/4"
        log("f1-"+mode,answer=project(result))

    partial=policy(cur,combined)
    for row in partial['bindings']:
        if row["task_id"]==combined and row["experiment"]=="p2":
            row['miss']=[]
    partial_answer=ask(db,cur,partial)
    assert estimates(partial_answer)['p']=="1/2"
    assert [r['reason'] for r in partial_answer['observations']]==[F1]*3+['counted']
    assert db.get_task(cur)==original and db.audit()
    log("f1-unclassified-conflict",answer=project(partial_answer))

def f3_tests():
    place=ROOT/'f3'
    place.mkdir()
    db=client(place)
    uid=start(db,'Map',plans(True))
    record(db,uid,read("j","off","probe","a",claim="jade",stance="contradicts"))
    distinct=policy(uid)
    aliases=policy(uid,methods={"j":"P","p":"P","p2":"P","l":"L"})
    only_j=policy(uid,methods={"j":"J"})
    only_p=policy(uid,methods={"p":"P"})
    for objective in OBJECTIVES:
        for name,bindings,denied in (("none",None,["j","p"]),("j",only_j,["j","p"]),("p",only_p,["j","p"]),
                                     ("distinct",distinct,["j"]),("alias",aliases,["j","p","p2"])):
            result=ask(db,uid,bindings,objective,compare_history=True)
            assert repeats(result)==denied,(name,project(result))
            assert sorted(result["history_effect"]["skipped_as_repeat"])==denied
            if bindings is None and objective!="note_rank":
                assert not {"snapshot","reason","verified","observations"}.intersection(result)
        log("f3-"+objective,distinct=project(ask(db,uid,distinct,objective)),
            alias=project(ask(db,uid,aliases,objective)),mixed=repeats(ask(db,uid,only_p,objective)))

    record(db,uid,read("p","on","probe.plum","b"))
    explicit=ask(db,uid,distinct)
    legacy=ask(db,uid,None,"score")
    assert not any(w["reason"]==F1 for w in explicit["warnings"])
    assert explicit['remaining_hypotheses']==["plum"]
    assert any(w["reason"]==F1 for w in legacy["warnings"])
    assert ask(db,uid,aliases)["reason"]==F1
    log("f3-outcomes",explicit=project(explicit),legacy=project(legacy),alias=project(ask(db,uid,aliases)))

    rows=plans(True)
    rows[1]=plan('l','jade',8,text=SENTINEL+"j")
    bridge=start(db,"Bridge",rows)
    bind=policy(bridge,methods={"j":"J","p":"P"})
    record(db,bridge,[failed("j","A")])
    assert repeats(ask(db,bridge,bind))==["j","l"]
    record(db,bridge,rewind("at.A")+read("j","off","try.j","A1",claim="jade",stance="contradicts")+
           read("l","off","try.l","A2",claim="jade",stance="contradicts")+read("p","on","try.p","A3"))
    relay=ask(db,bridge,bind)
    assert [r["reason"] for r in relay["observations"]]==["attempt_withdrawn","counted",F1,F1],project(relay)
    relay_transfer=policy(uid,bridge,methods={"j":"J","p":"P"})
    same=ask(db,uid,relay_transfer)
    assert same["observations"][-4:]==relay["observations"]
    log("f3-bridge",result=project(relay))

    rows=plans()
    rows[-1]=plan('p2','plum',7,("jade","plum"))
    subset=start(db,'Subset',rows)
    record(db,subset,read("p","on","full","p1"))
    assert repeats(ask(db,subset,policy(subset)))==["p","p2"]
    record(db,subset,read("p2","off","part","p2",order=["jade","plum"]))
    small=ask(db,subset,policy(subset))
    assert not any(w["reason"]==F1 for w in small["warnings"])
    assert [r['reason'] for r in small["observations"]]==['counted','counted']
    log("f3-incomparable",result=project(small))

    retry=start(db,'Retry',plans(True))
    record(db,retry,[failed('p','A')])
    rules=policy(retry)
    for obj in OBJECTIVES:
        denied=ask(db,retry,rules,obj)
        allowed=ask(db,retry,rules,obj,retry_failed=['at.A'],compare_history=True)
        assert repeats(denied)==['p','p2'] and not repeats(allowed)
        assert allowed['attempts'][0]["retry_requested"]
        assert not allowed["history_effect"]["skipped_as_repeat"]
    record(db,retry,[failed('p2','B')])
    still=ask(db,retry,rules,retry_failed=['at.A'])
    assert repeats(still)==['p','p2']
    assert not repeats(ask(db,retry,rules,retry_failed=['at.A','at.B']))
    err=[reject(ValueError,ask,db,retry,rules,retry_failed=items) for items in (['at.A','at.A'],['missing'])]
    err.append(reject(ValueError,ask,db,uid,distinct,retry_failed=['at.a']))
    log('f3-retry',blocked=project(denied),allowed=project(allowed),second=project(still),errors=err)
    free=start(db,"Free",plans(True))
    event=failed('j','free')
    del event['experiment']
    event.update(text=SENTINEL+'j')
    record(db,free,[event])
    assert repeats(ask(db,free,policy(free)))==repeats(ask(db,free,None,"score"))==['j','p']
    bound=policy(free,subset,methods={})
    bound['bindings']=[dict(task_id=subset,experiment='p',method='P',hit=['on'],miss=['off'])]
    remote=ask(db,free,bound)
    assert not any(r['used'] for r in remote['observations']) and db.audit()
    log("f3-free",free_repeats=repeats(ask(db,free,policy(free))),no_remote_transfer=project(remote))


class Channels:
    def __init__(self, path, watch=False):
        self.path=path
        self.command=[str(CLI),"--db",str(path/"profile.db")]
        if watch:
            self.command+=["--watch",str(path/"watch.json")]

    async def __aenter__(self):
        from mcp import Client, StdioServerParameters
        params=StdioServerParameters(command=self.command[0],args=self.command[1:]+["serve"])
        self.session=Client(params,mode="legacy",read_timeout_seconds=45)
        self.client=await self.session.__aenter__()
        log("stdio",command=[CLI.name,"--db","profile.db"]+(["--watch","watch.json"] if "--watch" in self.command else [])+["serve"])
        return self

    async def __aexit__(self,*args):
        return await self.session.__aexit__(*args)

    async def compare(self, name, db, uid, opts, error=False):
        policy_file=self.path/'binding.json'
        policy_file.write_bytes(canon(opts["policy"]))
        command=self.command+["--json","recommend",uid]
        args=dict(task_id=uid,**TARGET,**opts)
        for k,v in {**TARGET,**opts}.items():
            flag="--"+k.replace('_','-')
            if isinstance(v,bool):
                if v:
                    command.append(flag)
            else:
                command.extend((flag,str(policy_file) if k=="policy" else str(v)))
        if error:
            python=reject(ValueError,db.recommend,**args)
        else:
            python=db.recommend(**args)
        cli=subprocess.run(command,capture_output=True,timeout=45)
        mcp=await self.client.call_tool("continuum_recommend",args)
        details=dict(name_label=name,objective=opts['objective'],cli_exit=cli.returncode,
                     mcp_error=mcp.is_error,offset=opts.get('offset',0),request_hash=sha(canon(args)),
                     cli_command=[Path(c).name if str(self.path) in c or c==str(CLI) else c for c in command])
        if error:
            log("stale-page",**details,python=python,stdout=cli.stdout.decode(),stderr=cli.stderr.decode())
            assert cli.returncode==2 and mcp.is_error
        else:
            assert cli.returncode==0,(cli.returncode,cli.stdout,cli.stderr)
            assert not mcp.is_error,mcp
            as_json=json.loads(cli.stdout)
            assert as_json==python,(as_json,python)
            assert mcp.structured_content==python,(mcp.structured_content,python)
            assert len(canon(python))<=24576 and SENTINEL.encode() not in canon(python)
            log("same-interfaces",**details,response_bytes=len(canon(python)),digest=sha(canon(python)),
                cli_stderr=cli.stderr.decode(),recommended=python["recommended"],reason=python["reason"],
                shortened=project(python) if len(python["observations"])<10 else None)
        return python

def prepare(path, value=b"ON", lease=7200):
    path.mkdir()
    for h,v in zip(H,[b'OFF',b'OFF',value]):
        (path/h).write_bytes(v)
    sources=[dict(kind="file",path=h,source=h,conditions=TARGET["conditions"]) for h in H]
    (path/'watch.json').write_bytes(canon(dict(workspace="lab",sources=sources)))
    db=client(path,watch=True)
    rows=plans(True)
    uid=start(db,'Direct',rows,guard=True,lease=lease)
    record(db,uid,sample(path,rows[0],'jade','j')+sample(path,rows[1],'lime','l'))
    opts=dict(policy=policy(uid,confirm=True),objective='note_rank',direct_confirmation=True,compare_history=True)
    return db,uid,opts

def finish(db, uid, revision):
    return db.finish_task(uid,"Reading completed",conclusions=['plum'],expected_revision=revision,**TARGET)

async def f2_positive():
    path=ROOT/'positive'
    db,uid,opts=prepare(path)
    original=snapshot(path/'profile.db')
    assert db.recommend(uid,**TARGET,policy=opts["policy"])["recommended"] is None
    async with Channels(path,True) as interfaces:
        for obj in OBJECTIVES:
            request=dict(opts,objective=obj)
            advice=await interfaces.compare("before",db,uid,request)
            assert advice['reason']=="direct_observation_required" and advice['verified'] is False
            assert advice['target']=="plum" and advice["required_outcome"]=="on" and advice["recommended"]=="p"
            assert advice['remaining_hypotheses']==["plum"] and repeats(advice)==['j','l']
            assert [r["hypotheses"] for r in advice["ranked"]]==[p["hypotheses"] for p in plans(True)[-2:]]
            assert all(r["remaining_hypotheses"]==["plum"] and r["required_outcome"]=="on" for r in advice["ranked"])
            for kw in [dict(max_cost=4),dict(max_seconds=1),dict(max_risk=0)]:
                limited=db.recommend(uid,**TARGET,**request,**kw)
                assert limited["recommended"] is None and limited["reason"]==next(iter(kw))
            edge=db.recommend(uid,**TARGET,**request,max_cost=5,max_seconds=2,max_risk=1)
            assert [r["id"] for r in edge['ranked']]==['p']
            switch=deepcopy(request)
            switch["policy"]["confirmations"][0]["outcome"]="off"
            invalid=db.recommend(uid,**TARGET,**switch)
            assert invalid['reason']=='invalid_confirmation' and invalid["recommended"] is None
        before=reject(ConflictError,finish,db,uid,4)
        assert original==snapshot(path/'profile.db')
        selection=advice["ranked"][0]
        entries=sample(path,selection,"plum","measured")
        bad=deepcopy(entries)
        bad[-1].update(hypotheses=selection['remaining_hypotheses'])
        err=reject(ValueError,record,db,uid,bad)
        assert original==snapshot(path/'profile.db') and db.get_task(uid)['revision']==4
        log("f2-rejections",premature=before,truncated=err,revision=4,unchanged=original)
        rev=record(db,uid,entries)
        oldrev=reject(ConflictError,finish,db,uid,4)
        for obj in OBJECTIVES:
            confirmation=await interfaces.compare("after",db,uid,dict(opts,objective=obj))
            assert confirmation['reason']=='already_confirmed' and confirmation['verified'] is False
            assert confirmation['confirmed_by']==dict(attempt="at.measured",evidence_id="ev.measured",experiment=selection["id"])
    complete=finish(db,uid,rev)
    assert complete["completion"]=="verified" and db.audit()
    log("f2-positive",old_revision=oldrev,measured=entries[1]["result"],proof=confirmation["confirmed_by"],
        completion=complete["completion"])

async def f2_negative():
    for scenario in ("off","timeout","stale","only-proof","other-plan"):
        path=ROOT/scenario
        db,uid,opts=prepare(path,b"OFF" if scenario=="off" else b"ON")
        answer=db.recommend(uid,**TARGET,**opts)
        row=answer['ranked'][1 if scenario=="other-plan" else 0]
        if scenario=="timeout":
            entries=[failed(row['id'],'timed')]
        else:
            entries=sample(path,row,"plum","measured")
            if scenario=='only-proof':
                entries=entries[:1]
        rev=record(db,uid,entries)
        checked=db.recommend(uid,**TARGET,**opts)
        if scenario=='stale':
            assert checked["reason"]=="already_confirmed"
            (path/"plum").write_bytes(b"OFF")
            async with Channels(path,True) as interfaces:
                await interfaces.compare("watch",db,uid,dict(opts,snapshot=checked["snapshot"]),error=True)
            checked=db.recommend(uid,**TARGET,**opts)
        if scenario=='other-plan':
            assert checked['reason']=='already_confirmed' and checked['confirmed_by']['experiment']=='p2'
        else:
            assert checked.get("confirmed_by") is None and checked['reason']!='already_confirmed'
        if scenario in ('only-proof','other-plan'):
            result=finish(db,uid,rev)['completion']
            assert result=="verified"
        else:
            result=reject(ConflictError,finish,db,uid,rev)
        if scenario=="timeout":
            assert repeats(checked)==['j','l','p','p2']
            allowed=db.recommend(uid,**TARGET,**opts,retry_failed=['at.timed'])
            assert allowed["recommended"]=='p'
        if scenario=="off":
            assert entries[1]["outcome"]=="off" and answer['required_outcome']=="on"
        assert db.audit()
        log("f2-"+scenario,result=project(checked),finish=result)


async def f1_pages():
    place=ROOT/'multi'
    place.mkdir()
    db=client(place)
    cur=start(db,"Pages",plans())
    filler=start(db,"Backlog",plans())
    for batch in range(10):
        entries=[]
        for i in range(batch*10,(batch+1)*10):
            entries+=read('l','on','batch'+str(i),f"read{i:03d}",claim="lime")
        record(db,filler,entries)
    bad=start(db,'Dispute',plans())
    record(db,bad,mixed())
    clean=db.get_task(cur)
    async with Channels(place) as channels:
        for obj in OBJECTIVES:
            options=dict(policy=policy(cur,filler,bad),objective=obj,compare_history=True)
            page=first=await channels.compare("history",db,cur,options)
            assert first['next_offset'] and first["totals"]["observations"]==103
            assert not any(r['task_id']==bad for r in page["observations"])
            assert estimates(first)==dict(j="1/2",l="101/102",p="1/2",p2="1/2")
            assert first["recommended"]==('l' if obj=='note_rank' else 'j')
            assert first["history_effect"]["without_attempts"]=="j"
            assert not first["history_effect"]["skipped_as_repeat"]
            sizes=[len(canon(first))]
            combined=list(page["observations"])
            while page["next_offset"] is not None:
                offset=page["next_offset"]
                assert offset>page["offset"]
                page=await channels.compare("history",db,cur,dict(options,offset=offset,snapshot=first["snapshot"]))
                assert page["snapshot"]==first["snapshot"] and page["offset"]==offset
                assert page["recommended"]==first["recommended"] and page["totals"]==first["totals"]
                combined.extend(page["observations"])
                sizes.append(len(canon(page)))
            assert len(combined)==103 and [r["attempt"] for r in combined[:100]]==[f"at.read{i:03d}" for i in range(100)]
            assert all(r["used"] for r in combined[:-3])
            assert all(r["task_id"]==bad and not r["used"] and r["reason"]==F1 for r in combined[-3:])
            log("f1-pagination",objective=obj,pages=sizes,seen=len(combined),counted=sum(r['used'] for r in combined),
                disputed=[r["attempt"] for r in combined if not r["used"]])
        follow=dict(options,snapshot=first["snapshot"],offset=first["next_offset"])
        await channels.compare("limit",db,cur,dict(follow,max_cost=25),error=True)
        other=deepcopy(follow)
        other["policy"]["bindings"][2]["method"]="other"
        await channels.compare("binding",db,cur,other,error=True)
        record(db,bad,rewind("at.other","ev.other"))
        await channels.compare("history",db,cur,follow,error=True)
        assert estimates(db.recommend(cur,**TARGET,**options))['p']=="3/4"
        assert db.get_task(cur)==clean and db.audit()

def lease_start():
    path=ROOT/'lease'
    db,uid,opts=prepare(path,lease=30)
    answer=db.recommend(uid,**TARGET,**opts)
    rev=record(db,uid,sample(path,answer['ranked'][0],"plum","measured"))
    assert db.recommend(uid,**TARGET,**opts)['reason']=="already_confirmed"
    return db,uid,rev,time.monotonic()

def lease_end(state):
    db,uid,rev,then=state
    time.sleep(max(0,31-(time.monotonic()-then)))
    error=reject(ConflictError,finish,db,uid,rev)
    assert db.get_task(uid)['revision']==rev and db.audit()
    log("f2-expired-lease",seconds_elapsed=round(time.monotonic()-then,2),message=error,revision=rev)

if __name__=="__main__":
    assert __version__==('2.7.1' if phase=='candidate' else '2.7.0')
    assert Path(sys.prefix).resolve() in CLI.resolve().parents
    if phase=="seed":
        profile_seed()
    else:
        profile()
    if phase=="candidate":
        state=lease_start()
        f1_tests()
        f3_tests()
        asyncio.run(f2_positive())
        asyncio.run(f2_negative())
        asyncio.run(f1_pages())
        lease_end(state)
    log("done",phase=phase,version=__version__)
