"""Вторичный анализ именно прежних контрольных состояний; не смешивать с новыми прогонами."""
from collections import Counter
import json
from pathlib import Path
import re
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit as a


def calibration():
    path=a.LAB/"private/field_p02/inventory/final/verified.jsonl"
    assert a.sha(path.read_bytes())=="54399159a7086e49bef757d7bc1aab40a22573eb0b44bad86ecf84a661654dce"
    records={c["id"]:c for c in a.table(path)}
    coverage=a.table(a.HERE/"coverage.jsonl")
    rows=[]
    for i,c in enumerate(a.primary,1):
        m=records[c["id"]]
        assert c["log"]==m["receipt_sha256"] and c["judge"]==m["judge"]
        assert c["metadata"]==m["meta_sha256"] and c["lock"]==m["lock_sha256"]
        assert re.fullmatch(r"roles/field_p02/logs/(main[0-9]+|legacy)-v1/p02-[0-9a-f]{16}\.json",m["receipt"])
        raw=(a.LAB/m["receipt"]).read_bytes()
        assert a.sha(raw)==c["log"]
        old=json.loads(raw)
        assert old["status"]=="stable_triplet" and old["id"]==c["id"] and old["meta"]==c["metadata"]
        history=old["records"]
        assert len(history)==9
        vectors={}
        for k,tag in enumerate(("parent","reference","partial")):
            xs=history[k::3]
            assert all(name==tag and run==j and data[0]=="assessed" and data==xs[0][2]
                       for j,(name,run,data) in enumerate(xs))
            row=xs[0][2][1:]
            assert set(row)<={"ok","mismatch","reject","empty","loss"}
            assert len(row)==c["positive_count"]
            role=tag if tag!="partial" else "wrong"
            assert row.count("ok")==coverage[i-1]["witness"][role]
            vectors[tag]=row
        left,right=vectors["parent"],vectors["partial"]
        shared=sum(l!="ok" and r!="ok" for l,r in zip(left,right))
        assert shared>0
        rows.append(dict(step=i,source=c["log"],parent=left,wrong=right,shared=shared,
                         identical=left==right,both_all_failed=left.count("ok")==right.count("ok")==0,
                         mask_equal=all((x=="ok")== (y=="ok") for x,y in zip(left,right))))
    a.fixed(a.HERE/"calibration.jsonl",b"".join(map(a.encode,rows)))
    print("verified",len(rows),"vectors",sum(r["identical"] for r in rows),
          "same failure mask",sum(r["mask_equal"] for r in rows),"both zero",sum(r["both_all_failed"] for r in rows))
    print("all positions",Counter((x,y) for row in rows for x,y in zip(row["parent"],row["wrong"])))


if __name__=="__main__":
    calibration()
