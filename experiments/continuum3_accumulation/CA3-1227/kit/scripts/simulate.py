"""Generate fictional QA data. No participants, product outcomes or API calls."""
import argparse
import hashlib
from pathlib import Path
from study import K, STRATA, EMPTY, SHA, MODEL, digest, emit, schedule, norm


def generate(n=3,mode="equal"):
    projects=[f"sim-{i:02}" for i in range(1,n+1)]
    cases=[]
    for f in projects:
        for t in range(1,201):
            for slot in range(9 if t in K else 1):
                cases.append(dict(project=f,step=t,slot=slot,stratum=STRATA[((slot or t)-1)%4],
                    task=digest(["fake-task",f,t,slot]),snapshot=digest(["state",f,t+int(slot>0)]),
                    judge=digest(["fake-judge",f,t,slot])))
    design=dict(stage="synthetic",baseline=SHA,projects=projects,seed=274200,
        model=MODEL,effort="xhigh",checkpoints=list(K),probe_slots=8,
        cost_basis="fictional",cases_sha256=hashlib.sha256(emit(cases)).hexdigest(),
        protocol_sha256=digest(["TEST ONLY",mode]))
    plan=schedule(design,cases)
    done={}
    rows=[]
    for p in plan:
        t,slot,a,rid=p["step"],p["slot"],p["arm"],p["id"]
        pre=done.get(p["parent"],EMPTY)
        post=pre if slot or a=="A" else digest(["memory",rid,pre])
        done[rid]=post
        ok=int(slot<=4 if slot else t%2==0)
        if mode=="growth" and a=="D":
            if slot:
                ok=int(slot <= {10:4,25:4,50:5,100:6,200:7}[t])
            elif t>100:
                ok=int(t%4!=3)
        if mode=="recent" and slot and a in ("D","D10"):
            ok=int(slot<=6)
        start=p["wave"]*10000+p["position"]*100
        rows.append(dict(id=rid,stage="synthetic",session="SIM-"+rid[:24],task=p["task"],
            snapshot=p["snapshot"],judge=p["judge"],before=pre,after=post,model=MODEL,
            effort="xhigh",confirmed=None,receipt=digest(["fake",rid]),started_ms=start,
            ended_ms=start+80,status="judged",success=ok,critical=0,stale=0,repeat_errors=0,
            reinvestigations=0,cost_microusd=100,memory_microusd=0 if a=="A" else 10,
            input_tokens=100,cached_input=20,output_tokens=40,missing_reason=None))
    return design,cases,plan,rows


if __name__=="__main__":
    arg=argparse.ArgumentParser(description=__doc__)
    arg.add_argument("directory",type=Path)
    arg.add_argument("--mode",choices=("equal","growth","recent"),default="equal")
    arg.add_argument("--projects",type=int,default=3)
    args=arg.parse_args()
    d,c,p,r=generate(args.projects,args.mode)
    root=args.directory
    root.mkdir(exist_ok=False,parents=True)
    (root/"design.json").write_bytes((norm(d)+"\n").encode())
    (root/"cases.jsonl").write_bytes(emit(c))
    (root/"plan.jsonl").write_bytes(emit(p))
    (root/"results.jsonl").write_bytes(emit(r))
    print("SYNTHETIC ONLY",args.mode,len(r))
