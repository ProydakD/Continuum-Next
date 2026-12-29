"""Exploratory paired project bootstrap. No inferential or release gate."""
import json
import random
from pathlib import Path
import argparse
from analyze import analyze
from study import read_plan,lines


def bootstrap(report,seed=274200,draws=10000):
    names=report["family_order"]
    if len(names)<2:
        return {"stage":report["stage"],"status":"one family, no interval"}
    vectors=[]
    for f in names:
        a=report["families"][f]["comparisons"]
        h=a[200]["probe"]["D10"]["delta_pp"]
        vectors.append(dict(H200=h,M200=a[200]["probe"]["D0"]["delta_pp"],
            G=h-a[50]["probe"]["D10"]["delta_pp"],
            Q=a[200]["prefix"]["B"]["delta_pp"],E=a[200]["prefix"]["B"]["saving_pct"]))
    rng=random.Random(seed)
    values={k:[] for k in vectors[0] if all(v[k] is not None for v in vectors)}
    n=len(names)
    for _ in range(draws):
        sample=rng.choices(vectors,k=n)
        for k in values:
            values[k].append(sum(x[k] for x in sample)/n)
    result={k:None for k in vectors[0]}
    for k,s in values.items():
        s.sort()
        result[k]=[s[int((draws-1)*p)] for p in (0.025,0.975)]
    return dict(stage=report["stage"],flags=report["flags"],projects=n,seed=seed,
                draws=draws,exploratory_only=True,percentile_95=result,
                note="Whole families, floor indices. Small samples cannot establish equivalence.")


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory",type=Path)
    folder=cli.parse_args().directory
    design,schedule=read_plan(folder)
    print(json.dumps(bootstrap(analyze(design,schedule,lines(folder/"results.jsonl"))),indent=2))
