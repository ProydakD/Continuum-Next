"""Вне Docker: тесты связывания, маски и воспроизводимости. Не читает сдачи."""
import json
from pathlib import Path
import sys
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit as a
import secondary
import run


def binding(i,lock):
    c=a.cards[i-1]
    return dict(closed=True,report_sha=lock,task_sha=c["task"],judge_sha=c["judge"],
                visible_sha=c["visible"],snapshot_sha=c["snapshot"])


def reject(params,edits):
    try:
        secondary.check_step(1,edits,**params)
    except ValueError:
        return
    raise AssertionError("Should reject incorrect binding")


def validate():
    lock=a.sha((a.HERE/"secondary.lock.json").read_bytes())
    checks=0
    with patch.object(a.bridge,"check",side_effect=AssertionError("Unwanted container")):
        good=binding(1,lock) | dict(edit_sha=a.replacements({}))
        for k in good:
            reject(good | {k:False if k=="closed" else "0"*64},{})
        reject(good,a.reference(1))
        for i in range(1,201):
            masks,_,_=secondary.authorize(i,**binding(i,lock))
            for mask in masks:
                observed=[x["reference"] for x in mask["checks"]]
                if all(observed):
                    ref=secondary.classify(mask,observed)
                    assert not ref["technical"] and all(r["state"]=="match" for r in ref["checks"])
                assert secondary.classify(mask,None)=={"technical":True,"checks":[]}
                checks+=1
        assert checks==350

    fixtures={}
    for entry in a.table(a.HERE/"receipts.jsonl"):
        if entry["name"].startswith(("pairs/","additional/")):
            r=entry["receipt"]
            fixtures[r["script"],r["edit"]]=r["result"]

    def historical(key,edits,text):
        r=fixtures[a.sha(text.encode()),a.replacements(edits)]
        assert key in (c["key"] for c in a.cards[:2])
        return dict(ok=True,output="DIAG:"+json.dumps(r["observed"]))

    # Явная имитация транспортного слоя на уже проверенных результатах, не новый запуск Docker.
    with patch.object(a.bridge,"check",side_effect=historical) as mocked:
        for i in (1,2):
            for edits in ({},a.reference(i)):
                rec=secondary.check_step(i,edits,edit_sha=a.replacements(edits),**binding(i,lock))
                assert all(row["stable"] and not row["technical"] for row in rec["panels"])
                differences=[c for row in rec["panels"] for c in row["checks"] if c["state"]=="different"]
                assert bool(differences)==(not edits)
        assert mocked.call_count==12
    explained={}
    for entry in a.table(a.HERE/"receipts.jsonl"):
        if entry["name"].startswith("explain/"):
            r=entry["receipt"]
            explained[r["script"],r["edit"]]=r["observed"]

    def detailed(key,edits,text):
        r=explained[a.sha(text.encode()),a.replacements(edits)]
        return dict(ok=True,output="DETAIL:"+json.dumps(r))

    with patch.object(a.bridge,"check",side_effect=detailed) as mocked:
        for i in (53,121,149,153,173,193):
            for edits in ({},a.reference(i)):
                rec=secondary.check_focus(i,edits,edit_sha=a.replacements(edits),**binding(i,lock))
                assert rec["stable"] and not rec["technical"]
                assert rec["observed"]==explained[rec["script"],rec["edit"]]
        assert mocked.call_count==24
    print("verified: 200 bindings, 350 masks, 6 focus panels, 8 rejected mismatches; simulated transport only",lock)


if __name__=="__main__":
    validate()
