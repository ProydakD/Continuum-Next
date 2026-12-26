"""Probe cross-version recommendation paging on a fresh database.
Usage: python -I -S -B cursor_upgrade.py /path/to/Continuum-Next
Only imports the two accepted wheels in separate interpreters.
"""
from pathlib import Path
import collections
import hashlib
import json
import subprocess
import sys
import tempfile

TARGET = {"version":"v2", "conditions":"bench"}
def plan(k,text,cost):
    return dict(kind="experiment",id=k,text=text,cost=cost,seconds=1,risk=0,
                hypotheses=["a","b"],outcomes=[dict(id="yes",excludes=["a"]),
                dict(id="no",excludes=["b"])],**TARGET)

def fact(k,claim,stance,conditions="bench"):
    return dict(kind="evidence",id=k,text=claim,claim=claim,source="meter."+k,
                stance=stance,version="meter1",project_version="v2",conditions=conditions)

def reading(k,claim,label):
    proof = fact("proof."+k,claim,"supports")
    return [proof,dict(kind="attempt",id="try."+k,text="Read",experiment=k,
                       source=proof["source"],status="observed",hypotheses=["a","b"],cost=2,
                       seconds=1,evidence_id=proof["id"],result="ok",outcome=label,retry_when="next",**TARGET)]

def start(db,label,entries):
    task=db.create_task(label,"Locate","Read",version="v2",required_conclusions=["b"])["id"]
    db.claim_task(task,expected_revision=1)
    records=[dict(kind="claim",id=h,text=h,scope="service") for h in ("a","b")]+entries
    for i in range(0,len(records),20):
        db.checkpoint_task(task,"Read","Next",expected_revision=2+i//20,release=False,entries=records[i:i+20])
    return task

def seed(db):
    current=start(db,"current",[plan("scan.a%03d"%i,"other %d"%i,1) for i in range(130)]+[plan("scan.b","B",2)])
    donor=start(db,"past",[plan("scan.b","B",2),plan("alias","B",2),
                           *reading("scan.b","b","yes"),*reading("alias","a","no"),
                           fact("extra","a","contradicts","stage")])
    bindings=[dict(task_id=k,experiment="scan.b",method="read.b",hit=["yes"],miss=["no"])
              for k in (current,donor)]
    return dict(workspace="lab",task_id=current,scope="service",bindings=bindings,**TARGET)

def read(wheel,path):
    sys.path.insert(0,str(wheel))
    import continuum_next
    req=json.load(sys.stdin)
    db=continuum_next.Store(Path(path),actor="operator",strict=True)
    policy=req.get("policy") or seed(db)
    args=dict(policy=policy,objective="note_rank",compare_history=True,**TARGET)
    if "offset" in req:
        args.update(offset=req["offset"],snapshot=req["snapshot"])
    try:
        page=db.recommend(policy["task_id"],**args)
    except ValueError as exc:
        print(json.dumps({"error":str(exc)}))
        return
    print(json.dumps(dict(policy=policy,version=continuum_next.__version__,snapshot=page["snapshot"],
                          next_offset=page["next_offset"],recommended=page["recommended"],
                          ranked=[r["id"] for r in page["ranked"]],total=page["totals"]["ranked"])))

def probe(root):
    wheels=[root/"artifacts"/("cn-27%d"%v)/"accepted"/"wheel"/("continuum_next-2.7.%d-py3-none-any.whl"%v) for v in [2,3]]
    with tempfile.TemporaryDirectory() as work:
        path=Path(work)/"history.sqlite3"
        def ask(which,req):
            result=subprocess.run([sys.executable,"-I","-S","-B",str(Path(__file__).resolve()),"--read",str(wheels[which]),str(path)],
                                  check=True,text=True,capture_output=True,input=json.dumps(req),cwd=work)
            return json.loads(result.stdout)
        def run(first,rest,req):
            page=ask(first,req)
            pages=[]
            rows=[]
            for _ in range(20):
                if "error" in page:
                    return {"rejected":True,"error":page["error"],"pages":pages}
                rows.extend(page["ranked"])
                pages.append({k:page[k] for k in ("version","snapshot","next_offset","recommended","total")} |
                             dict(on_page=len(page["ranked"])))
                if page["next_offset"] is None: break
                page=ask(rest,dict(policy=page["policy"],offset=page["next_offset"],snapshot=page["snapshot"]))
            counts=collections.Counter(rows)
            expected={"scan.a%03d"%i for i in range(130)}|{"scan.b"}
            return dict(rejected=False,pages=pages,rows=len(rows),unique=len(counts),
                        duplicates=sorted(k for k,v in counts.items() if v>1),missing=sorted(expected-set(rows)))
        req={"policy":ask(0,{})["policy"]}
        return {"wheels":{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in wheels},
                "old":run(0,0,req),"new":run(1,1,req),"upgrade":run(0,1,req),"rollback":run(1,0,req)}

if __name__=="__main__":
    if sys.argv[1]=="--read":
        read(*sys.argv[2:])
    else:
        print(json.dumps(probe(Path(sys.argv[1]).resolve()),ensure_ascii=False,indent=2))
