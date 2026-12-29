"""Переносимая опись проверок без путей источников, запросов и правок."""
from datetime import datetime
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit as a
import series
import run
import variants
import extra
import explain


def assert_receipt(path,header,seal):
    raw = path.read_bytes()
    receipt = json.loads(raw)
    assert a.encode(receipt)==raw, path
    assert receipt["binding"]==series.SEALS[seal]
    when = json.loads((a.HERE / seal).read_bytes())["utc"]
    assert datetime.fromisoformat(receipt["utc"]) >= datetime.fromisoformat(when)
    assert all(receipt[k]==v for k,v in header.items()), path
    return receipt


def collect():
    series.verify()
    receipts = a.HERE / "receipts"
    result = {}
    def add(name, header, seal):
        receipt = assert_receipt(receipts / name,header,seal)
        assert name not in result
        data = receipt.get("result")
        if data and not receipt.get("original"):
            assert data["edit"] == header["edit"] and data["script"]==header["script"]
        result[name]=receipt

    for folder,other,test,seal in (
        ("pairs","replicated",run.REGISTRY,"sealed.json"),
        ("additional","additional-repeat",a.table(a.HERE/"additional.jsonl"),"additional.sealed.json"),
    ):
        for row in test:
            i = row["step"]
            if folder=="pairs":
                run.material(i)
            else:
                extra.material(row)
            for label in ("parent","reference"):
                digest = a.witness(i,label)["trial"]["edit"]
                assert digest==a.replacements({} if label=="parent" else a.reference(i))
                header = dict(step=i,variant=label,edit=digest,judge=row["judge"],script=row["script"])
                for which in (folder,other):
                    add(f"{which}/{i:03}-{label}.json",header,seal)

    for scope in ("variants","supplement"):
        registry,_ = variants.data(scope)
        assert registry == a.table(a.HERE / (scope+".jsonl"))
        for row in registry:
            for folder,kind in ((scope,"check"),(scope,"judge"),(scope+"-replicated","check")):
                header={k:row[k] for k in ("step","variant","edit","judge","script")}
                header["original"] = kind=="judge"
                add(f"{folder}/{row['variant']}-{kind}.json",header,scope+".sealed.json")

    items,binding = explain.assemble()
    for _,_,_,slip in items:
        for rep in (1,2):
            name = f"explain/{slip['step']:03}-{slip['variant']}-{rep}.json"
            add(name,slip | dict(attempt=rep),"explain.sealed.json")
    assert set(result)=={p.relative_to(receipts).as_posix() for p in receipts.rglob("*.json")}
    assert len(result)==1610
    packed = b"".join(a.encode({"name":k,"receipt":v}) for k,v in sorted(result.items()))
    a.fixed(a.HERE / "receipts.jsonl",packed)
    print("verified",len(result),a.sha(packed))


if __name__=="__main__":
    collect()
