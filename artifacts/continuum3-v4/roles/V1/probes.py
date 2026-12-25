"""Положительные проверки и мутации только копий и объектов в RAM."""
import gzip
import json
from pathlib import Path
import tempfile

import adapt
import cross
import rules
import traces
from align import verify
from base import read, save, OUT, F, R, projects, canonical

PASSED = []


def rejected(name, func, *args):
    try:
        func(*args)
    except AssertionError:
        PASSED.append(name)
        return
    raise RuntimeError(name)


def write_series(folder, rows):
    raw = b"".join(canonical(row)+b"\n" for row in rows)
    (folder/"decisions.jsonl.gz").write_bytes(gzip.compress(raw,compresslevel=1,mtime=0))


if __name__=="__main__":
    verify()
    folder = Path(tempfile.mkdtemp(dir=R,prefix="controls-"))
    pub,secret,src = next(projects("I"))
    law = rules.truth(pub,secret)[0]
    assert law==secret["rule"]
    rejected("I_changed_key",rules.truth,pub,secret | {"rule":"1"*len(law)})
    rows = (src/"FULL.jsonl").read_bytes().splitlines()
    commitment = json.loads(rows[13])
    assert commitment["event"]=="commit"
    commitment["payload"]["support"]=[]
    rows[13]=canonical(commitment)
    (folder/"FULL.jsonl").write_bytes(b"\n".join(rows)+b"\n")
    rejected("I_invalid_commit",rules.chain,folder/"FULL.jsonl",pub["project"],"FULL")

    pub,secret,src = next(projects("III"))
    with gzip.open(src/"decisions.jsonl.gz","rt") as file:
        rows=list(map(json.loads,file))
    write_series(folder,rows)
    assert traces.evaluate(pub,secret,folder)[0]==read(R/"III.json")[0]
    write_series(folder,[rows[0]]+rows)
    rejected("III_duplicate",traces.evaluate,pub,secret,folder)
    write_series(folder,rows[:-1])
    rejected("III_missing",traces.evaluate,pub,secret,folder)
    first = next(x for x in rows if x["series"]=="prefix")
    first["checks"][0]["cost"]=0
    write_series(folder,rows)
    rejected("III_unpaid_prefix",traces.evaluate,pub,secret,folder)
    first["checks"][0]["cost"]=1
    snap = next(x for x in rows if x["series"]=="snapshot:512")
    snap["anchor"]="0"*64
    write_series(folder,rows)
    rejected("III_prefix_substitution",traces.evaluate,pub,secret,folder)

    pub,secret,src = next(projects("IV"))
    assert adapt.evaluate(pub,secret,src)==read(R/"IV.json")[0]
    pub["scenarios"]["111"][-1]["budget"]+=1
    rejected("IV_unequal_budget",adapt.task_truth,pub,secret)
    pub,secret,src = next(projects("V"))
    assert cross.evaluate(pub,secret,src)[0]==read(R/"V.json")[0]
    secret["variants"][0]["port"]=(secret["variants"][0]["port"]+1)%5
    rejected("V_mismatched_port",cross.evaluate,pub,secret,src)
    save(OUT/"probes.json", {"rejected":PASSED,"unchanged_examples":["I","III","IV","V"]})
