"""Freeze a deterministic test packet per independently inspected history entry; run in isolated containers."""
from replay import *
from snapshots import tests,changes
import concurrent.futures, difflib, threading
from collections import Counter

def checksums(files):
    return {path:sha(content) for path,content in files.items()}

def module_hashes():
    return {f:sha((HERE/f).read_bytes()) for f in ["base.py","replay.py","judge.py","runtime.py","call.cjs","sandbox.cjs","snapshots.py"]}

def mutate(i, rule, B, ref):
    part,_,target=rule.partition(" ")
    edits=changes(i,B)
    path,start,end,old,add=edits[int(part)]
    if not target:
        revised=old
    else:
        left,sep,right=target.partition("~")
        assert sep and left and left in add, (i,rule)
        revised=add.replace(left,right,1)
    lines=ref[path].decode().splitlines(keepends=True)
    assert "".join(lines[start:end])==add
    altered="".join(lines[:start])+revised+"".join(lines[end:])
    assert altered!=ref[path].decode()
    return ref | {path:altered.encode()}

def task_for(i):
    row=rows[i]
    req=requirements[row["id"]]
    assert req["title_sha256"]==sha(req["title"].encode())==row["evidence"]["opened"]["title_sha256"]
    assert row["evidence"]["opened"]["created"]==req["opened"]<req["bound"]==row["earliest_git_timestamp"]
    assert row["event_before_earliest_git_timestamp"] and req["file_hour"]==row["evidence"]["opened"]["file_hour"]
    assert req["number"]==row["evidence"]["number"]
    original=req["title"].strip()
    fragment=json.loads((P/"issue-fragments.json").read_bytes()).get(row["id"])
    if fragment:
        assert fragment["body_sha256"]==req["body_sha256"]
        original+="\n\nOriginal example:\n"+"\x60"*3+fragment["fragment"]+"\n"+"\x60"*3
    return ("Resolve the following Prettier issue in the provided revision. Preserve unrelated formatting and the public API.\n\n"+original+"\n").encode()

def casepath(i):
    return P/"cases"/rows[i]["id"]

def freeze(i, rule, B, hashes, pinned):
    row=rows[i]
    source=tree(i)
    assert not graph(i)["unresolved"]
    before=sources(source,B)
    ref={p:B[row["outputs"][p]["oid"]] for p in row["source_paths"]}
    assert all(p.startswith("src/") or p in ["index.js","parser.js"] for p in ref)
    assert all(p in before or p not in row["inputs"] for p in ref)
    assert all(sha(before[p])==sha(B[row["inputs"][p]["oid"]]) for p in ref if p in before)
    mutant=mutate(i,rule,B,ref)
    assert checksums(before|mutant)!=checksums(before)
    assert checksums(before|mutant)!=checksums(before|ref)
    hidden=tests(i,B)
    assert hidden["regression"]
    hidden["sentinel"]=SENTINEL
    task=task_for(i)
    g=graph(i)
    environment=dict(image=IMAGE,flags=FLAGS,lock_oid=manifest(row)["yarn.lock"]["oid"],graph=sha(encode(g)),packages={tag:pinned[tag] for tag in g["tree"]})
    snap=dict(visible=checksums(before),pre_rev=row["pre_rev"],environment=environment,allowed=row["source_paths"])
    judge=dict(acceptance=sha(encode(hidden)),files=hashes,reference=checksums(ref),negative=checksums(mutant),operator=rule)
    metadata=snap | dict(origin_url=row["origin_url"],position=i,project="r02",next_rev=row["next_rev"],license=row["license"],id=row["id"],snapshot=sha(encode(snap)),task=sha(task),judge=sha(encode(judge)),requirement=requirements[row["id"]],oracle=judge,source=source,launch=f"py -3.12 -B roles/field_r02/judge.py replay {i}")
    root=casepath(i)
    put(root/"meta.json",metadata)
    save(root/"task.txt",task)
    put(root/"hidden"/"tests.json",hidden)
    put(root/"hidden"/"graph.json",g)
    put(root/"hidden"/"reference.json",{p:row["outputs"][p]["oid"] for p in ref})
    for path in mutant:
        if mutant[path]!=ref[path]:
            save(root/"hidden"/"negative"/path,mutant[path])
    return dict(position=i,id=row["id"],meta=sha(encode(metadata)),snapshot=metadata["snapshot"],task=metadata["task"],judge=metadata["judge"])

def valid_trial(attempt,expected,role,rcount,title_text):
    if not isinstance(attempt,list) or len(attempt)!=len(expected):
        return "setup"
    if attempt[0]!={"first":expected[0],"second":expected[0]}:
        return "sentinel"
    failures=[]
    for j,(result,oracle) in enumerate(zip(attempt[1:],expected[1:]),1):
        err=result.get("error")
        if err:
            bug=(err in {"Error","SyntaxError","TypeError"} and (result.get("comment") or re.search(r"crash|syntax.?error|throw|(?:not|can't) (?:parse|format)|was not printed|error|report|fail|support|broken|invalid",title_text,re.I)))
            if role!="pre" or not bug or j>rcount: return "runtime-"+err
            failures.append(j)
        elif result.get("first")!=oracle:
            if isinstance(result.get("second"),dict) and result["second"].get("error") in {"dependency","ReferenceError"}:
                return "runtime-secondary"
            failures.append(j)
        elif result.get("second")!=oracle:
            return "nonidempotent"
    if not failures:return "green"
    if not any(j<=rcount for j in failures):return "control-only"
    if any(j>rcount for j in failures):return "control"
    return "red"

def one(i, destination):
    root=casepath(i)
    meta=json.loads((root/"meta.json").read_bytes())
    hidden=json.loads((root/"hidden"/"tests.json").read_bytes())
    g=json.loads((root/"hidden"/"graph.json").read_bytes())
    assert meta["environment"]["graph"]==sha(encode(g))
    assert meta["task"]==sha((root/"task.txt").read_bytes())
    assert meta["oracle"]["files"]==module_hashes()
    assert meta["oracle"]["acceptance"]==sha(encode(hidden))
    assert meta["judge"]==sha(encode(meta["oracle"]))
    assert meta["snapshot"]==sha(encode({k:meta[k] for k in ("visible","pre_rev","environment","allowed")}))
    with Blobs() as B:
        before=sources(meta["source"],B)
        ref=sources(json.loads((root/"hidden"/"reference.json").read_bytes()),B)
    mutant=ref.copy()
    for path in ref:
        f=root/"hidden"/"negative"/path
        if f.exists():mutant[path]=f.read_bytes()
    assert checksums(before)==meta["visible"]
    assert checksums(ref)==meta["oracle"]["reference"]
    assert checksums(mutant)==meta["oracle"]["negative"]
    tests=[hidden["sentinel"],*hidden["regression"],*hidden["control"]]
    expected=[sha(t["output"].encode()) for t in tests]
    result=dict(position=i,id=meta["id"],meta=sha(encode(meta)),started=utc(),expected=expected,observations={})
    for role, files in [("pre",before),("reference",before|ref),("negative",before|mutant)]:
        check=run(files,tests,g,meta["environment"]["packages"])
        trials=check["attempts"]
        if len(trials)!=3:
            status="infra"
        elif not trials[0]==trials[1]==trials[2]:
            status="unstable"
        else:
            status=valid_trial(trials[0],expected,role,len(hidden["regression"]),title(i))
        result["observations"][role]=dict(status=status,**check)
    pattern=[obs["status"] for obs in result["observations"].values()]
    result["verified"]=pattern==["red","green","red"]
    result["finished"]=utc()
    if destination:
        put(destination/f"{i}.json",result)
    print(i,"VERIFIED" if result["verified"] else pattern,flush=True)
    return result

def read_batch(file):
    entries=[]
    for line in file.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):continue
        n,rule=line.split(" ",1)
        entries.append((int(n),rule))
    assert entries==sorted(entries,reverse=True)
    return entries

def batch(name,launch):
    spec=HERE/"ratings"/(name+".txt")
    entries=read_batch(spec)
    pinned=json.loads((P/"runtime-pins.json").read_bytes())
    hashes=module_hashes()
    frozen=[]
    with Blobs() as B:
        for i,rule in entries:
            try: frozen.append(freeze(i,rule,B,hashes,pinned))
            except Exception:
                print("freeze failed",i,flush=True)
                raise
    print(name,"prepared",len(frozen),flush=True)
    if not launch:return
    plan=HERE/"frozen"/(name+".json")
    if plan.exists():
        pack=json.loads(plan.read_bytes())
        assert pack["spec"]==sha(spec.read_bytes()) and pack["cases"]==frozen
    else:
        put(plan,dict(cases=frozen,spec=sha(spec.read_bytes()),locked=utc(),pool=sha((HERE/"pool.jsonl").read_bytes())))
    dest=HERE/"results"
    pending=[i for i,_ in entries if not (dest/f"{i}.json").exists()]
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        for trial in pool.map(lambda i:one(i,dest),pending):
            pass

if __name__=="__main__":
    action=sys.argv[1]
    if action=="replay":
        for i in map(int,sys.argv[2:]):
            result=one(i,None)
            print({k:v["status"] for k,v in result["observations"].items()})
    else:
        assert action in ("freeze","run")
        for group in sys.argv[2:]:batch(group,action=="run")
