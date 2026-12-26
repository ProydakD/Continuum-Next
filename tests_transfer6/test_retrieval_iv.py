"""Локальная интеграционная проверка V → IV на разрешённой dev-задаче iv-01.

В журнале остаются только хеши, размеры и количество проб. Не приёмка патча.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from experiments.continuum3_v6.memory import provenance
from experiments.continuum3_v6.retrieval.full import Full
from experiments.continuum3_v6.retrieval.selection import digest, pack
from experiments.continuum3_v6.retrieval.worker import answer
from experiments.continuum3_v6.sessions.controller import behavior, trial
from experiments.continuum3_v6.sessions.projection import event, public_tree, visible
from experiments.continuum3_v6.sql import SearchIndex
from experiments.continuum3_v6.worlds import generate


def observe(index, folder, wheel):
    raw = index.read_bytes()
    task = next(t for t in json.loads(raw)["cases"] if t["case"] == "iv-01" and t["split"] == "dev")
    tree = public_tree(index, task)
    first, last = [event(obs, i+1) for i, obs in enumerate(task["observations"])]
    # Управляемое требование восстановить обе сессии, не утверждение об их
    # независимости или применимости в текущей ревизии проекта.
    history = []
    for obs, parents in ((first, []), (last, [first["id"]])):
        history.append(dict(id=obs["id"], rev=1, session=obs["id"], source=obs["source"],
                            field=obs["key"], env=obs["conditions"], version=obs["version"],
                            run=obs["source_version"], text=obs["payload"]["text"],
                            active=True, requires=parents, observation=obs))
    noise = next(t["visible"]["events"][:256] for t in generate("V", "dev", 0) if t["panel"] == "main")
    history += noise
    query = dict(source=last["source"], field=last["key"], env=last["conditions"],
                 version=last["version"], need=1, text=task["requirement"])
    projections = {"empty": [], "public": [first, last]}
    with Full(folder / "full.db", wheel) as full, SearchIndex(folder / "sql.db") as sql:
        for indexer in (full, sql):
            indexer.build(history)
        for label, store, variant in (("FULL", full, "shared"), ("EXACT", sql, "exact"), ("HYBRID", sql, "hybrid")):
            result = answer(store, query, variant, [8, 4096])
            if not result["stable"] or result["result"]["status"] != "ok" or result["cost"]["bytes"] > 4096:
                raise ValueError("invalid answer")
            projections[label] = [row["observation"] for row in result["result"]["records"]]
            if projections[label] != projections["public"]:
                raise ValueError("changed historical observations")
        full.withdraw(first["id"])
        projections["withdraw"] = answer(full, query, "shared", [8, 4096])["result"]["records"]
        if projections["withdraw"]:
            raise ValueError("inactive support")
    report = {}
    for label, records in projections.items():
        probe = trial(visible(task, records), tree, lambda _: False, False)
        if probe["result"]["status"] != "no_submission" or any(
                step["action"] not in ("search", "read") for step in probe["trace"]):
            raise ValueError("outside read-only contract")
        report[label] = dict(input=probe["visible_sha256"], n=len(probe["trace"]),
                             first=behavior(probe)[0], trace=digest(behavior(probe)),
                             bytes=probe["visible_bytes"], reads=sum(
                                 step["action"] == "read" for step in probe["trace"]))
    if not all(report[label] == report["public"] for label in ("FULL", "EXACT", "HYBRID")):
        raise ValueError("non-reproducible probes")
    return dict(case="iv-01", split="dev", index=sha256(raw).hexdigest(),
                wheel=provenance(wheel)["sha256"], snapshot=task["snapshot"],
                history=digest(history), query=digest(query), observations=digest([first, last]),
                changed_first=report["empty"]["first"] != report["FULL"]["first"],
                patched=False, trials=report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="IV/1 только чтение")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--wheel", type=Path)
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=args.out) as folder:
        result = observe(args.index, Path(folder), args.wheel)
    with (args.out / "iv.json").open("xb") as file:
        file.write(pack(result) + b"\n")
    print("IV read-only; changed first action:", result["changed_first"])
