"""Проверка состава, хронологии и границ учёта именно закрытого пилота field-20261227."""
from collections import Counter
from datetime import datetime
from pathlib import Path
import tempfile

from src.files import CONFIG, ROOT, read, ref, rows, sha
from src.freeze import DESIGN, FINAL, check, validate
from src.oracle.release import RAW as RAW_KEY
from src.provenance import roster

COUNTS = dict(donor=3, calibration=24, instrument=2, transfer=72, metered=63, context=6, known=6)
COMMON = {"track","family","event","repeat","arm","split","session_id","input_hash","oracle_ref",
          "raw_ref","status","metrics"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def baseline():
    old, new = ROOT/"registration/package", ROOT/"raw/baseline"
    for filename in ("replay.json","tide-170.json","transfer-sensitivity.json","wildwood-100.json"):
        a, b = read(old/"checks"/filename), read(new/filename)
        if filename == "replay.json":
            require(a.pop("python")=="3.12.16" and b.pop("python")=="3.12.7", filename)
        require(a==b,filename)
    paths = sorted((new/"baseline").glob("*.json"))
    require(len(paths)==10, "baseline size")
    for path in paths:
        a, b = read(old/"baseline/results"/path.name), read(path)
        if path.stem in ("before","after","summary"):
            require(a.pop("python")=="3.12.16" and b.pop("python")=="3.12.7",path.name)
        if path.stem in ("before","after"):
            def remove_ids(tree):
                if isinstance(tree,dict):
                    here = int("snapshot" in tree)
                    if here:
                        value = tree.pop("snapshot")
                        require(isinstance(value,str) and len(value)==64, "temporary identifier")
                    return here+sum(remove_ids(v) for v in tree.values())
                if isinstance(tree,list):
                    return sum(remove_ids(v) for v in tree)
                return 0
            n = 8 if path.stem=="before" else 12
            require(remove_ids(a)==remove_ids(b)==n,"paging temporary IDs")
        require(a==b,path.name)
    require(sha(ROOT/"src/paired.py")==sha(old/"scripts/paired.py"),"paired copy")
    require(read(ROOT/"raw/environment/before.json")==read(ROOT/"raw/environment/after.json"),
            "inventory outside laboratory")
    print("Historical outputs: seven JSON + three checks; inventory unchanged")


def closed():
    design = check()
    started = datetime.fromisoformat(design["registered"])
    require(design["sealed_files"]==1148 and design["sha256"]==sha(DESIGN),"pre-run archive")
    boundary = read(ROOT/"audit/closed.json")
    keys_after = datetime.fromisoformat(boundary["utc"])
    source = ROOT/"audit/before-keys.sha256"
    files = validate(source)
    require(len(files)==2523 and boundary["keys_absent"] and boundary["sha256"]==sha(source),
            "before-key checkpoint")
    extra = {ref(x) for x in (ROOT/"raw").rglob("*") if x.is_file()}-files.keys()
    commands = {f"raw/commands/{tag}.{ext}" for tag in ("final-replay","reference-live")
                for ext in ("json","start","log")}
    require(extra == commands | RAW_KEY | {"raw/environment/after.json"}, "unexpected raw record")
    for path in (ROOT/"raw/commands").glob("*.json"):
        item = read(path)
        require(item["exit_code"]==0 and sha(path.with_suffix(".log"))==item["log_sha256"],path.name)
        require(read(path.with_suffix(".start"))=={"argv":item["argv"],"utc":item["start_utc"]},
                "command start mismatch")
        if path.stem in ("b-final","c-machine","c-first","c-second"):
            require(started <= datetime.fromisoformat(item["start_utc"])
                    <= datetime.fromisoformat(item["end_utc"]) <= keys_after,path.name)
    sessions = rows(ROOT/"derived/sessions.jsonl")
    require(Counter(x["stage"] for x in sessions)==COUNTS and len(sessions)==boundary["sessions"],
            "reader roster")
    for s in sessions:
        a,b = datetime.fromisoformat(s["start"]),datetime.fromisoformat(s["finish"])
        require(a<=b and s["turns"]==2,s["session_id"])
        if s["stage"] in FINAL:
            require(started <= a <= b <= keys_after,s["session_id"])
        else:
            require(b < started, "development after registration")
    invites = rows(ROOT/"registration/invitations.jsonl")
    require(len(invites)==len({(r["session_id"],r["turn"]) for r in invites})==168,"invitations")
    for x in invites:
        f=ROOT/"raw/readers"/x["session_id"]/f"invite-{x['turn']}.txt"
        require(x["config"]==CONFIG and sha(x["prompt"])==sha(f), "invitation changed")
    for stage in ("context","metered"):
        folders = [ROOT/s["raw_ref"] for s in sessions if s["stage"]==stage]
        k1,k2 = ("received","delivered") if stage=="context" else ("finished","sent")
        previews = [read(f/"receipt-1.json")[k1] for f in folders]
        targets = [read(f/"receipt-2.json")[k2] for f in folders]
        require(max(previews) < min(targets), "preview barrier")
    with tempfile.TemporaryDirectory() as work:
        copy = Path(work)/"agents.jsonl"
        roster(copy)
        require(sha(copy)==sha(ROOT/"agents.jsonl"),"agent mismatch")
    agents = rows(ROOT/"agents.jsonl")
    require(Counter(a["channel"] for a in agents)=={"collaboration":121,"stateless_responses":65},
            "agent counts")
    for a in agents:
        require(a["requested"]==CONFIG and a["status"]=="completed",a["id"])
        require((a["confirmed"] is None)==(a["channel"]=="collaboration"),"configuration evidence")
    print("Checkpoints, chronology, roles, preview barriers and raw attempts: OK")


def coverage():
    streams = {f"derived/{name}/records.jsonl": n*8 for name,n in COUNTS.items()}
    for split,multiplier in (("dev",2),("heldout",3)):
        streams[f"raw/{split}_b/attempts.jsonl"] = multiplier*528
        streams[f"derived/{split}_c/events.jsonl"] = multiplier*1232
    for name,count in streams.items():
        records = rows(ROOT/name)
        require(len(records)==count,name)
        require(all(COMMON<=r.keys() for r in records),name+" missing fields")
        pairs = {(r["session_id"],r["family"],r["event"]) for r in records}
        require(len(pairs)==count,name+" duplicates")
    require(len([x for x in (ROOT/"derived").rglob("*") if x.suffix in (".json",".jsonl")])==99,
            "result tables")
    print("Observation records:",sum(streams.values()),"in",len(streams),"streams")


if __name__ == "__main__":
    baseline()
    closed()
    coverage()
