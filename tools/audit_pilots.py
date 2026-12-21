"""Повторное оценивание сохранённых ответов и проверка байтов публичного транспорта. Без API."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from continuum_next import Store
from continuum_next.selection import select_claims
from examples.dispatch_rule import allocate
from experiments.dispatch import presentations


def check(ok: bool, subject: str) -> None:
    if not ok:
        raise ValueError(f"audit failed: {subject}")


def independent_answer(case: dict) -> dict:
    entries = case["early"] + case["delta"]
    withdrawn = {item["target"] for item in entries if item["kind"] == "withdraw"}
    observations = [e for e in entries if e["kind"] == "evidence" and e["id"] not in withdrawn]
    offers = {}
    open_ids = set()
    for claim in entries:
        if claim["kind"] != "claim":
            continue
        reports = [e for e in observations if e["claim"] == claim["id"]]
        if (reports and all(e["stance"] == "supports" for e in reports)
                and open_ids.issuperset(claim["requires"])):
            open_ids.add(claim["id"])
            if claim["id"] in ("A", "B", "C", "D"):
                values = dict(x.split("=") for x in reports[0]["text"].split("; "))
                offers[claim["id"]] = (int(values["rate"]) * case["query"]["hours"], int(values["fee"]))
    feasible = sorted(k for k, (cap, _) in offers.items() if cap >= case["query"]["demand"])
    ranking = sorted(feasible, key=lambda x: offers[x][1])
    return {"selected": ranking[0] if ranking else "NONE", "feasible": feasible,
            "total": sum(cap for cap, fee in offers.values())}


def verify(folder: Path) -> dict:
    plan = json.loads((folder / "plan.json").read_bytes())
    summary = json.loads((folder / "summary.json").read_bytes())
    with zipfile.ZipFile(folder / "source.zip") as archive:
        for name, fingerprint in plan["hashes"].items():
            check(hashlib.sha256(archive.read(name)).hexdigest() == fingerprint, f"source {name}")
    rows = [json.loads(line) for line in (folder / "trials.jsonl").read_bytes().splitlines()]
    check(plan["live"] and summary["status"] == "complete", "live status")
    check(len(rows) == plan["max_calls"] == summary["model_calls"], "run size")
    check(summary["unknown_usage"] == 0 and not (folder / "trial.sqlite3-wal").exists(), "closed ledger")
    arms = summary["arms"]
    counts = {arm: Counter() for arm in arms}
    by_case = iter(rows)
    pairs = Counter()
    with tempfile.TemporaryDirectory(dir=".") as scratch:
        copy = Path(scratch) / "trial.sqlite3"
        shutil.copyfile(folder / "trial.sqlite3", copy)
        store = Store(copy)
        check(store.audit(anchor=summary["audit"]["anchor"]) == summary["audit"], "audit head")
        tasks = store.bootstrap(limit=50)["tasks"][::-1]
        check(len(tasks) == len(plan["cases"]), "all tasks")
        for task, case in zip(tasks, plan["cases"]):
            expected = independent_answer(case)
            check(expected == case["oracle"], "independent oracle")
            packet = store.handoff(task["id"])
            selection = select_claims(packet, list("ABCD"))
            check(allocate(selection, **case["query"]) == expected, "deterministic rule")
            views = presentations(store, task["id"])
            views["shortlist"] = {k: selection[k] for k in ("included", "excluded")}
            views["basis"] = {**views["shortlist"], "basis": selection["basis"]}
            check(views["journal"] == {"initial": case["early"], "changes": case["delta"]}, "published facts")
            arms_in_order = (["writer"] if "writer" in arms else []) + case["order"]
            exact = {}
            for arm in arms_in_order:
                row = next(by_case)
                check((row["world"], row["arm"]) == (case["id"], arm), "schedule")
                req, answer = row["request"], row["answer"]
                check(req["model"] == plan["model"] and row["model"].startswith(plan["model"]), "model")
                check(req["reasoning"]["effort"] == plan.get("reasoning", "none"), "effort")
                check(req["store"] is False and "previous_response_id" not in req and "tools" not in req, "isolation")
                check(req["max_output_tokens"] == plan["output_limit"], "output limit")
                check(req["instructions"] == plan["writer" if arm == "writer" else "reader"], "instructions")
                totals = counts[arm]
                totals.update(completed=1, input_tokens=row["input_tokens"], output_tokens=row["output_tokens"])
                if arm == "writer":
                    check(json.loads(req["input"]) == {"initial": case["early"]}, "writer input")
                    check(answer["memo"].strip() == views["memo"]["memo"], "memo identity")
                    continue
                check(json.loads(req["input"]) == {"query": case["query"], "record": views[arm]}, "public input")
                correct = {key: value == answer[key] for key, value in expected.items()}
                check(type(answer["total"]) is int, "numeric type")
                correct["feasible"] = sorted(answer["feasible"]) == expected["feasible"]
                correct["exact"] = all(correct.values())
                check(correct == row["correct"], "scores")
                totals.update(correct)
                exact[arm] = correct["exact"]
            if "next" in exact:
                pairs["next_only" if exact["next"] and not exact["journal"] else
                      "journal_only" if exact["journal"] and not exact["next"] else "tie"] += 1
        check(all(dict(totals) == arms[k] for k, totals in counts.items()), "summary")
    return {"requests": len(rows), "worlds": len(tasks), "rule_exact": len(tasks),
            "pairs_next_vs_journal": dict(pairs),
            "input": sum(r["input_tokens"] for r in rows), "output": sum(r["output_tokens"] for r in rows)}


def paired_inputs(folder: Path) -> list:
    trials = [json.loads(line) for line in (folder / "trials.jsonl").read_bytes().splitlines()]
    return [(t["world"], t["arm"], {k: v for k, v in t["request"].items() if k not in ("model", "reasoning")})
            for t in trials]


if __name__ == "__main__":
    root = Path("artifacts")
    runs = {tag: verify(root / tag) for tag in ("dispatch-01", "dispatch-02", "dispatch-03", "dispatch-04")}
    check(paired_inputs(root / "dispatch-02") == paired_inputs(root / "dispatch-03"), "paired input identity")
    old = [(i, request) for i, arm, request in paired_inputs(root / "dispatch-03") if arm == "shortlist"]
    new = [(i, request) for i, arm, request in paired_inputs(root / "dispatch-04") if arm == "basis"]
    for _, request in new:
        packet = json.loads(request["input"])
        check(len(packet["record"].pop("basis")) == 4, "missing prerequisites")
        request["input"] = json.dumps(packet, sort_keys=True, separators=(",", ":"))
    check(new == old, "post hoc change is not limited to basis")
    print(json.dumps(runs, indent=2))
