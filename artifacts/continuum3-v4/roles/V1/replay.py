"""Сравнение двух каталогов: семантика каждой БД, физические якоря, профили."""
from collections import Counter
import json
from pathlib import Path
import sqlite3

from align import verify, BLIND
from base import read, save, sha, fingerprint, file_sha, R, F, SIZE, OUT


def ledger(path, anchors):
    """Каждый head проверяется в его собственном времени, а не просто отбрасывается."""
    assert not any(p.stat().st_size for p in path.parent.glob("*.sqlite3-wal"))
    db = sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True)
    db.row_factory = sqlite3.Row
    stable, heads, moments = {}, {}, {}
    head = "0"*64
    anchors.add(fingerprint(dict(workspace="lab",heads={})))
    try:
        # Стенды публикуют только новые правила (у всех task_id единственная ревизия).
        events = []
        for pos,row in enumerate(db.execute("SELECT * FROM events ORDER BY seq"),1):
            item = dict(row)
            digest = item.pop("digest")
            item["payload"] = json.loads(item["payload"])
            assert digest==fingerprint(item)
            task = item["task_id"]
            assert item["seq"]==pos and item["previous"]=="0"*64 and task not in heads
            assert item["workspace"]=="lab" and item["revision"]==1
            moments[task]=item.pop("at")
            heads[task]=digest
            events.append(item)
            head = sha(bytes.fromhex(head+digest))
            anchors.add(fingerprint(dict(workspace="lab",heads=heads)))
        state = read(path.parent/"memory.json")
        assert state.pop("head")==head and state["cursor"]==len(events)
        stable["memory"]=state
        stable["events"]=events
        stable["schema"]=[list(row) for row in db.execute("SELECT type,name,sql FROM sqlite_master ORDER BY name")]
        snapshots = []
        tables = {row[1] for row in stable["schema"] if row[0]=="table"}
        assert "search_snapshots" in tables or not events
        cached = db.execute("SELECT * FROM search_snapshots ORDER BY task_id") if "search_snapshots" in tables else ()
        for row in cached:
            rec = dict(row)
            text = rec["packet"]
            assert sha(text.encode())==rec.pop("checksum")
            rec["packet"]=json.loads(text)
            task = rec["task_id"]
            context = rec["packet"]["task"]
            assert context.pop("head")==heads[task] and context.pop("created_at")==moments[task]
            snapshots.append(rec)
        assert len(snapshots)==len(events)
        stable["snapshots"]=snapshots
        for table, in db.execute("SELECT name FROM sqlite_master WHERE type='table'"):
            if table not in ("events","search_snapshots"):
                assert table.isidentifier()
                stable[table]=sorted([list(row) for row in db.execute('SELECT * FROM "' + table + '"')])
    finally:
        db.close()
    return fingerprint(stable),len(events)


def normalize(data, anchors, context=""):
    if isinstance(data,list):
        return [normalize(v,anchors,context) for v in data]
    if not isinstance(data,dict):
        return data
    result = {}
    for key,v in data.items():
        if key=="anchor" and data.get("mode")=="FULL":
            assert v in anchors, (context,v)
            continue
        if key in ("process_peak_rss_bytes","process_peak_bytes") or key.endswith("_ns") or key=="ns":
            if isinstance(v,dict):
                assert set(v)==set("events execution judge measurement proposal rights search write".split())
                assert all(isinstance(s,int) and s>=0 for s in v.values())
            else:
                assert isinstance(v,int) and v>=0,(key,v)
            continue
        result[key]=normalize(v,anchors,key)
    return result


def semantic_tree(folder, stats):
    actual = read(folder/"done.json")
    files = {z.relative_to(folder).as_posix():z for z in folder.rglob("*") if z.is_file()}
    for name,digest in actual["files"].items():
        assert file_sha(files[name])==digest
    usage = read(folder/"usage.json")
    assert usage.pop("bytes")==sum(p.stat().st_size for k,p in files.items() if k not in ("usage.json","done.json"))
    assert usage["input"]==actual["input"] and usage["requests"]==0 and usage.pop("start")<=usage.pop("finish")
    content = {"input":actual["input"]}
    anchors = set()
    for name,path in files.items():
        if path.name=="ledger.sqlite3":
            content[name],count=ledger(path,anchors)
            stats["databases"]+=1
            stats["events"]+=count
    for name,path in files.items():
        exempt = ("profile.json","transfer-profile.json","usage.json","done.json")
        if name in exempt or path.name=="ledger.sqlite3":
            continue
        if path.name=="memory.json" and path.with_name("ledger.sqlite3").exists():
            continue  # Состояние журнала уже проверено в ledger().
        if name.endswith(("-shm","-wal")):
            assert name.endswith("-shm") or path.stat().st_size==0
        content[name]=file_sha(path)
        stats["raw_files"]+=1
    for k in ("profile.json","transfer-profile.json","usage.json"):
        if k not in files:
            continue
        profile = usage if k=="usage.json" else read(files[k])
        content[k]=fingerprint(normalize(profile,anchors))
    return content


def compare(d,i):
    a=F/"trials"/d/str(i)
    b=R/"final/trials"/d/str(i)
    stats,rep = Counter(), Counter()
    before = semantic_tree(a, stats)
    after = semantic_tree(b, rep)
    assert stats==rep
    assert before==after,(d,i,[k for k in before.keys() | after.keys() if before.get(k)!=after.get(k)])
    orig,repeat = read(a/"done.json")["files"],read(b/"done.json")["files"]
    assert set(orig)==set(repeat)
    for k,tag in orig.items():
        if repeat[k]!=tag:
            assert k in ("profile.json","usage.json","transfer-profile.json")
            stats["volatile_"+k]+=1
        else:
            stats["identical_root_files"]+=1
    assert orig["result.json"]==repeat["result.json"]
    stats["matching_results"]+=1
    return stats,dict(semantic=fingerprint(before),before=file_sha(a/"done.json"),after=file_sha(b/"done.json"))


def audit():
    verify()
    totals,proofs = {},{}
    for d,n in SIZE.items():
        if d=="II":
            continue
        counts = Counter()
        for i in range(n):
            stats,proofs[f"{d}/{i}"]=compare(d,i)
            counts.update(stats)
        totals[d]=counts
        print(d,counts,flush=True)
    assert (R/"run.exit").read_text().strip()=="0"
    assert (R/"run.stderr").stat().st_size==0
    assert len(proofs)==856
    assert set(proofs)=={p.parent.relative_to(R/"final/trials").as_posix() for p in (R/"final/trials").glob("*/*/done.json")}
    save(R/"paired-digests.json",proofs)
    save(OUT/"replay.json",dict(blind=BLIND, runs=totals, projects=len(proofs), exit=0,
                                stdout=file_sha(R/"run.stdout"),stderr=file_sha(R/"run.stderr"),
                                digests=file_sha(R/"paired-digests.json")))


if __name__=="__main__":
    audit()
