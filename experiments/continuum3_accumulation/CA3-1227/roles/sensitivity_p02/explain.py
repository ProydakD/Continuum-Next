"""Явно исследовательская панель: почему сравнение бывает слабым или слишком строгим."""
import argparse
import json
from pathlib import Path
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit as a
import run
import variants

ALPHABET = {"both","first","second","neither","invalid","clean","unexpected","silent","unstable",
            "canonical","alternate","different","warning","rejected","loss","error"}


def script(row):
    i = row["step"]
    card, checks, _ = a.check_binding(i)
    spec = {k:v for k,v in checks.items() if k in ("dialect","configs","rule")}
    if row["mode"]=="repair":
        for local, original in zip(row["checks"][:2],checks["positive"],strict=True):
            assert local[0]==original["sql"]
            assert local[1:2]==([original["fixed"]] if original.get("fixed") else [])
    spec.update(row)
    return card["key"], "SPEC = " + repr(spec) + "\n" + (a.HERE / "inside_explain.py").read_bytes().decode()


def assemble():
    tests = a.table(a.PRIVATE / "explain.jsonl")
    items, slips = [],[]
    choices = {}
    for batch in ("variants","supplement"):
        _,edits = variants.data(batch)
        choices.update(edits)
    for row in tests:
        i = row["step"]
        key,source = script(row)
        params = {"parent":{}, "reference":a.reference(i)}
        if row["mode"]=="repair":
            params[f"{i:03}-a"] = choices[f"{i:03}-a"]
        if i==173:
            params["173-01"]=choices["173-01"]
        for label,edit in params.items():
            slip = dict(step=i,variant=label,edit=a.replacements(edit),script=a.sha(source.encode()),
                        judge=a.cards[i-1]["judge"],mode=row["mode"],size=len(row["checks"]))
            slips.append(slip)
            items.append((key,edit,source,slip))
    root = a.HERE
    seal = root / "explain.sealed.json"
    proof = dict(plan=a.sha((root / "EXTENSION.md").read_bytes()),seal=run.SEAL,items=slips,
                 inputs=a.sha((a.PRIVATE / "explain.jsonl").read_bytes()),
                 code={p:a.sha((root/p).read_bytes()) for p in
                       ("inside_explain.py","explain.py","variants.py","run.py")})
    if not seal.exists():
        a.fixed(seal,a.encode(proof | dict(utc=run.utc())))
    stored = json.loads(seal.read_bytes())
    del stored["utc"]
    assert stored==proof
    binding = a.sha(seal.read_bytes())
    print(len(items),binding,flush=True)
    return items,binding


def trial(key,edits,source,slip,binding,rep):
    name = f"{slip['step']:03}-{slip['variant']}-{rep}.json"
    path = a.HERE / "receipts/explain" / name
    header = dict(binding=binding,attempt=rep) | slip
    if path.exists():
        previous = json.loads(path.read_bytes())
        assert all(previous[k]==v for k,v in header.items())
        return
    stamp = run.utc()
    t = time.monotonic()
    report = a.bridge.check(key,edits,source)
    lines = [line[7:] for line in report["output"].splitlines() if line.startswith("DETAIL:")]
    observed = None
    if report["ok"] and len(lines)==1:
        values = json.loads(lines[0])
        if isinstance(values,list) and len(values)==slip["size"] and set(values)<=ALPHABET:
            observed = values
    elapsed = round(1000*(time.monotonic()-t))
    a.fixed(path,a.encode(header | dict(utc=stamp,ms=elapsed,observed=observed,
                                         output_sha256=a.sha(report["output"].encode()))))
    print(name,observed,elapsed,flush=True)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--binding")
    args = parser.parse_args()
    items, binding = assemble()
    if args.binding:
        assert args.binding == binding
        for rep in (1,2):
            for key, edits, source, slip in items:
                trial(key,edits,source,slip,binding,rep)
