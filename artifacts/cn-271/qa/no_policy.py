"""Run first with 2.7.0 (seed), then on a copy with the candidate (compare).
python -I -B -X utf8 no_policy.py <seed|compare> <fresh-sandbox>
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile

from continuum_next import __version__, Store

mode, target = sys.argv[1:]
root=Path(target).resolve()
env=dict(version="r9",conditions="isolated_ports")
h=["jade","lime","plum"]

def populate(path):
    db=Store(path,actor="ports")
    uid=db.create_task("Ports","Read","Next",version="r9")["id"]
    db.claim_task(uid,expected_revision=1)
    claims=[dict(kind="claim",id=x,text=x,scope="ports") for x in h]
    plan=dict(kind="experiment",id="p",text="read port",hypotheses=h,**env,
              outcomes=[dict(id="on",excludes=["jade","lime"]),dict(id="off",excludes=["plum"])],
              seconds=1,cost=0,risk=0)
    db.checkpoint_task(uid,"Read","Set",entries=claims+[plan],release=False,expected_revision=2)
    proof=dict(kind="evidence",id="proof",claim="plum",stance="supports",source="one",text="first",
               project_version="r9",conditions="isolated_ports",version="v1")
    trial=dict(kind="attempt",experiment="p",status="observed",text="read port",retry_when="Next cycle",
               seconds=1,cost=0,hypotheses=h,**env)
    first=dict(trial,id="a",source="one",result="on",outcome="on",evidence_id="proof")
    second=dict(trial,id="b",source="two",result="off",outcome="off")
    db.checkpoint_task(uid,"Read","Done",entries=[proof,first,second],release=False,expected_revision=3)
    assert db.audit()
    return uid

def canon(x):
    return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()

def compare(db,uid):
    result={}
    for obj in ("score","one_probe","note_rank"):
        for direct in (False,True):
            for comparison in (False,True):
                key=f"{obj}.direct={direct}.compare={comparison}"
                value=db.recommend(uid,**env,objective=obj,direct_confirmation=direct,compare_history=comparison)
                result[key]=dict(sha256=hashlib.sha256(canon(value)).hexdigest(),
                                 reason=value.get("reason"),recommended=value["recommended"],
                                 remaining=value["remaining_hypotheses"],
                                 attempts={r['id']:r["reasons"] for r in value["attempts"]})
    return result

source=root/"reference.db"
if mode=="seed":
    assert __version__=="2.7.0"
    root.mkdir()
    uid=populate(source)
    old=compare(Store(source,actor="ports",create=False),uid)
    (root/"expected.json").write_bytes(canon(dict(uid=uid,old=old)))
    print(json.dumps(dict(version=__version__,answers=old),indent=2))
elif mode=="compare":
    saved=json.loads((root/"expected.json").read_bytes())
    with tempfile.TemporaryDirectory(dir=root) as work:
        clone=Path(work)/"candidate.db"
        shutil.copyfile(source,clone)
        db=Store(clone,actor="ports",create=False)
        new=compare(db,saved["uid"])
        assert db.audit()
    diffs={k:dict(expected=saved['old'][k],actual=v) for k,v in new.items() if v!=saved['old'][k]}
    print(json.dumps(dict(version=__version__,comparisons=len(new),mismatches=len(diffs),diff=diffs),indent=2))
    raise SystemExit(1 if diffs else 0)
else:
    raise ValueError("use seed or compare")
