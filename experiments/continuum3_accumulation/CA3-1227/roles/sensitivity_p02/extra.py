"""Вторая, отдельная панель: ранее не детализированные 150 позиций."""
import argparse
import json
from pathlib import Path
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit as a
import run
import register


def build():
    tests = {}
    for path in sorted(a.PRIVATE.glob("extension-*.txt")):
        for line in path.read_text(encoding="utf8").splitlines():
            n, left, right, *fix = line.replace(r"\n","\n").split("|")
            i = int(n)
            assert i not in tests
            card, spec, _ = a.check_binding(i)
            cases = []
            for group, text in zip(("goal","keep"), (left,right)):
                one = {"dialect":spec["dialect"]}
                if "rule" in spec:
                    expect, sql = text.split(":",1)
                    assert expect in ("clean","warning","fixed")
                    one.update(rule=spec["rule"], configs=spec.get("configs",{}))
                    if expect=="fixed":
                        one.update(fixed=fix[0])
                else:
                    sql = text.replace("¦","|")
                    if group=="keep":
                        group = "guard"
                    expect = "accept" if group=="goal" else "reject"
                assert sql and sql not in [t if isinstance(t,str) else t["sql"] for t in spec["positive"]]
                cases.append(one | dict(group=group,expect=expect,sql=sql))
            assert len(fix)==sum("fixed" in c for c in cases)
            tests[i] = cases
    assert list(tests) == [i for i in range(1,201) if i not in a.QUEUE]
    return tests


def prepare():
    rows = []
    for i, cases in build().items():
        raw = a.encode(cases)
        text = register.script(json.loads(raw))
        a.fixed(a.PRIVATE / "additional" / f"{i:03}.json", raw)
        card = a.cards[i-1]
        rows.append(dict(step=i, task=card["task"], visible=card["visible"], snapshot=card["snapshot"],
                         judge=card["judge"], suite=a.sha(raw), script=a.sha(text.encode()),
                         goals=[[c["group"], c["expect"]] for c in cases]))
    a.fixed(a.HERE / "additional.jsonl", b"".join(map(a.encode, rows)))
    proof = dict(plan="bae6e4e20ac501a3a6f2f64ec7a0eb12fab8ec1896d7741e3ce353e729fd6170", seal=run.SEAL,
                 files={p:a.sha((a.HERE / p).read_bytes()) for p in
                        ["EXTENSION.md","additional.jsonl","extra.py","run.py"]},
                 materials={p.name:a.sha(p.read_bytes()) for p in sorted(a.PRIVATE.glob("extension-*.txt"))})
    assert proof["plan"] == proof["files"]["EXTENSION.md"]
    path = a.HERE / "additional.sealed.json"
    if not path.exists():
        a.fixed(path,a.encode(proof | dict(utc=run.utc())))
    rec = json.loads(path.read_bytes())
    del rec["utc"]
    assert rec == proof
    binding = a.sha(path.read_bytes())
    print(len(rows),binding,flush=True)
    return rows,binding


def material(row):
    i = row["step"]
    card, _, _ = a.check_binding(i)
    assert all(card[k] == row[k] for k in ("task","visible","judge","snapshot"))
    raw = (a.PRIVATE / "additional" / f"{i:03}.json").read_bytes()
    assert a.sha(raw)==row["suite"]
    text = register.script(json.loads(raw))
    assert a.sha(text.encode()) == row["script"]
    return card["key"],text


def check(row,edits,expected):
    key, text = material(row)
    assert a.replacements(edits)==expected
    a.bridge._validate(a.bridge._card(key)[1], edits)
    result = a.bridge.check(key,edits,text)
    lines = [line[5:] for line in result["output"].splitlines() if line.startswith("DIAG:")]
    observed = None
    if result["ok"] and len(lines)==1:
        try:
            values = json.loads(lines[0])
            if (isinstance(values,list) and len(values)==len(row["goals"])
                and all(isinstance(v,str) and (v in run.VALID or v.startswith("error:")) for v in values)):
                observed = [v if v in run.VALID else "error" for v in values]
        except (ValueError, RecursionError):
            pass
    return dict(edit=expected,script=row["script"],observed=observed,output_sha256=a.sha(result["output"].encode()))


def measure(row,binding,repeat):
    i = row["step"]
    root = a.HERE / "receipts" / ("additional-repeat" if repeat else "additional")
    for variant, edits in (("parent",{}),("reference",a.reference(i))):
        path = root / f"{i:03}-{variant}.json"
        edit = a.witness(i,variant)["trial"]["edit"]
        base = dict(step=i,variant=variant,binding=binding,edit=edit,script=row["script"],judge=row["judge"])
        if path.exists():
            rec = json.loads(path.read_bytes())
            assert all(rec[k]==v for k,v in base.items())
            continue
        stamp = run.utc()
        t = time.monotonic()
        result = check(row,edits,edit)
        out = base | dict(utc=stamp,ms=round(1000*(time.monotonic()-t)),result=result)
        a.fixed(path,a.encode(out))
        print(i,variant,result["observed"],out["ms"],flush=True)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--binding")
    parser.add_argument("--repeat", action="store_true")
    parser.add_argument("--steps",type=int,nargs="+")
    args = parser.parse_args()
    rows, binding = prepare()
    if args.binding:
        assert args.binding == binding
        for row in rows:
            if not args.steps or row["step"] in args.steps:
                measure(row,binding,args.repeat)
