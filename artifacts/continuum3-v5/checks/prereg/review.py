"""Автономные сверки rev1. Только открытые входы; --curated добавляет разрешённые task.json."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import sys

HERE = Path(__file__).resolve().parent
W = HERE.parents[1]
KIT = W.parent / "CN272-T5"
CODE = W / "integration/experiments/continuum3_v5"
sys.path[:0] = [str(W), str(CODE)]
import freeze
from corpus.audit import audit, similarities


def read(path):
    return json.loads((W / path).read_bytes())


def rows(path):
    with (W / path).open("rb") as stream:
        for line in stream:
            yield json.loads(line)


def sha(path):
    with (W / path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def canonical(v):
    return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def seal():
    actual = sha("sealed/prereg.json")
    assert actual == "069fbdd4c1a31d65087ef1242e4c275e2ceebf8c002788cb9520fd84cdee7c97"
    d = freeze.verify()
    snap = read("sealed/snapshot.json")
    assert sha("sealed/snapshot.json") == d["snapshot"]
    assert snap["code"] == d["code"] and snap["wheel"] == d["wheel"]
    assert snap["utc"] <= d["utc"]
    assert all(sha(CODE / name) == stamp for name, stamp in d["code"].items())
    for k, v in d["kit"].items():
        assert sha((KIT if (KIT / k).is_file() else KIT / "research") / k) == v
    for key, path in (("dependencies", "logs/env/freeze.out"),
                      ("host_check", "logs/architecture/check-before.out"),
                      ("linux", "architecture/results/check-run/system.json")):
        assert sha(path) == d["environment"][key]
    assert sha("stats/results/coverage-venv.json") == d["coverage"]
    assert d["inference"]["tail"] == 0.05 / 2 / d["inference"]["family"] == .0025
    assert len(set(m["seed"] for m in d["studies"].values())) == 6
    assert d["api"]["primary"] == "gpt-6.3-astra" and d["api"]["replication"] == "gpt-6.2-sol"
    assert d["api"]["reasoning_effort"] == "xhigh"
    plans = {}
    for name, item in d["studies"].items():
        design = read(Path("plans") / item["plan"])
        assert item["n"] == design["planned_n"] and design["tail"] == .0025
        assert item["metric"] == design["contrasts"] and item["target"] == design["goal"]
        assert item["check_rows"] == design["check_sha256"]
        criterion = design["planning_criterion"]
        plans[name] = dict(n=item["n"], check=design["check_clusters"], criterion=criterion,
                           nominal=design["nominal_alternative"], scenario=design["alternative"],
                           planning_power=design["at_alternative"][criterion]["estimate"],
                           joint_power_at_check=design["at_check_distribution"]["joint"]["estimate"])
    return dict(prereg=actual, snapshot=d["snapshot"], utc=d["utc"], code=len(d["code"]),
                kit=len(d["kit"]), plans=len(d["power"]), wheel=d["wheel"], design=plans)


def i():
    groups = defaultdict(list)
    for row in rows("worlds/results/check32-I.jsonl"):
        p = row["private"]
        if p["regime"] in ("return", "missing", "rename"):
            continue
        k = (row["project"], p["price"], p["frequency"])
        groups[k].append(canonical(row["visible"]))
    assert len(groups) == 128 and all(len(g) == 6 and len(set(g)) == 1 for g in groups.values())
    base = Path("applicability/results/check/tables")
    s = read(base / "freeze.json")
    assert s["worlds_sha"] == sha("worlds/results/check32-I.jsonl")
    values = {k: Fraction(v) for k, v in s["prices"].items()}
    assert len(values) == 8 and min(values, key=lambda a: (values[a], a)) == s["selected"] == "LAST"
    result = read(base / "result.json")
    assert result["proof"] == result["allowed"] and result["sql_equal"]
    return dict(equal_six_way_groups=len(groups), winner=s["selected"], candidate_price=result["cost"],
                baseline=float(values["LAST"]), eligible_steps=result["allowed"], blocked=result["blocked"])


def ii():
    paired = defaultdict(list)
    for row in rows("worlds/results/check32-II.jsonl"):
        paired[canonical(row["visible"])].append(row["private"]["kind"])
    assert len(paired) == 896
    assert all(sorted(k) in (["clean", "plausible"], ["obvious"]) for k in paired.values())
    check = Path("false_evidence/results/check")
    s = read(check / "freeze.json")
    choices = {k: (-Fraction(v["solved"]), Fraction(v["cost"]), k) for k, v in s["selection"].items()}
    assert len(choices) == 4 and min(choices, key=choices.get) == s["baseline"] == "SPLIT"
    totals = defaultdict(Counter)
    for e in rows(check / "events.jsonl"):
        if e["arm"] != "PROV":
            continue
        section = "hidden" if e["variant"] == "hidden" else "known_origins"
        totals[section].update(n=1, error=int(e["error"]), unsupported=int(e["unsupported"]))
    assert totals["known_origins"]["unsupported"] == totals["known_origins"]["error"] == 0
    summary = read(check / "summary.json")
    assert summary["mismatches"] == 0
    return dict(pairs=sum(len(g) == 2 for g in paired.values()), winner=s["baseline"], totals=totals,
                check=summary["metrics"]["II"])


def iii():
    selection = read("network/selection.json")
    assert selection["source_sha256"] == sha("worlds/results/check4-III.jsonl")
    cells, identical, seen = defaultdict(set), Counter(), set()
    for row in rows("worlds/results/check4-III.jsonl"):
        a, b = row["visible"]["mirrors"]
        p = row["private"]
        assert row["project"] not in seen
        seen.add(row["project"])
        assert set(a) == {"domain", "scope", "version", "inputs", "table", "probes", "history"}
        assert {**a, "history": b["history"]} == b
        changed = [(j, x, y) for j, (x, y) in enumerate(zip(a["history"], b["history"], strict=True)) if x != y]
        (j, x, y), = changed
        assert j == p["position"] and {**x, "value": y["value"]} == y
        assert a["inputs"][p["component"]] == x["input"] and p["order"] == int(x["value"] > y["value"])
        if p["variant"] == "grid":
            cells[p["block"]].add((p["component"], j, p["order"]))
        identical[p["family"]] += 1
    assert len(cells) == 4 and {len(c) for c in cells.values()} == {130}
    out = {}
    for role, styles in selection["scores"].items():
        best = min(styles, key=lambda k: (-Fraction(styles[k]["accuracy_b"]), styles[k]["total_tokens"], k))
        assert all(r["received"] == 1328 and r["missing_usage"] == 0 for r in styles.values())
        assert selection["styles"][role] == best
        panel = [r for r in rows("network/check.score/" + role + ".jsonl") if r["metric"] == "III"]
        assert len(panel) == 4 and all(r["a_done"] == r["a_sum"] and r["b_sum"] == r["n"] for r in panel)
        out[role] = dict(best=best, assigned=sum(r["n"] for r in panel),
                         done=sum(r["a_done"] for r in panel), correct=sum(r["a_sum"] for r in panel),
                         txt=sum(r["b_sum"] for r in panel),
                         missing_bounds=[statistics.mean(r["a_lo"] - r["b_hi"] for r in panel),
                                         statistics.mean(r["a_hi"] - r["b_lo"] for r in panel)])
    return dict(grid_blocks=len(cells), pairs=dict(identical), projects=len(seen), results=out,
                planned_assignments=297*166*2*9*2)


def iv():
    views = defaultdict(set)
    for row in rows("worlds/results/check32-IV.jsonl"):
        p = row["private"]
        k = p["signal_kind"]
        if k in ("absent", "reliable"):
            views[k, canonical(row["visible"])].add((p["port"], p["current"]))
    counts = Counter(k for k, _ in views)
    for (kind, _), outcomes in views.items():
        assert len(outcomes) == (4 if kind == "absent" else 2)
        assert len({port for port, _ in outcomes}) == (2 if kind == "absent" else 1)
    path = Path("routing/results/v2/check")
    check = read(path / "freeze.json")
    ranking = {k: (-v["share"], v["price"], k) for k, v in check["candidates"].items()}
    assert min(ranking, key=ranking.get) == check["baseline"] == "INDEX"
    stats = read(path / "summary.json")
    assert stats["totals"]["errors"] == 0
    return dict(views=counts, winner=check["baseline"],
                proved={k: stats["IV"][k]["proved"] for k in (*ranking, "FULL", "SQL")})


def v():
    folder = Path("architecture/results")
    series = folder / "check-run"
    plan = folder / "check-plan"
    inputs = read(series / "inputs.json")
    d = read("sealed/prereg.json")
    assert inputs["wheel_sha256"] == d["wheel"] and inputs["image"] == d["environment"]["docker"]
    for name, stamp in inputs["files"].items():
        if name.startswith(("architecture/", "memory/", "sql/")):
            assert stamp == d["code"][name]
    cases = {r["project"]: r for r in rows(plan / "projects.jsonl")}
    assert len(cases) == len({tuple(c["profile"]) for c in cases.values()}) == 12
    pairs = read(plan / "pairs.json")
    keys = [(x["project"], x["repeat"], k) for x in pairs for k in x["order"]]
    runs = list(rows(series / "runs.jsonl"))
    assert len(set(keys)) == len(keys) == 72
    assert keys == [(r["project"], r["repeat"], r["branch"]) for r in runs]
    clocks = defaultdict(list)
    for r in runs:
        c = cases[r["project"]]
        assert not r["failure"] and r["physical"]["integrity"] == [["ok"]]
        assert c["input_sha256"] == r["input_sha256"]
        assert c["step_sha256"] == r["step_sha256"] and c["reference_sha256"] == r["reply_sha256"]
        assert r["elapsed_ns"] == sum(x["elapsed_ns"] + (x["startup_ns"] if j else 0)
                                      for j, x in enumerate(r["segments"]))
        clocks[r["project"], r["branch"]].append(r["elapsed_ns"] / c["operations"])
    log_ratios = [math.log(statistics.median(clocks[k, "FULL"]) / statistics.median(clocks[k, "SQL"]))
                  for k in cases]
    diff = -math.expm1(statistics.mean(log_ratios))
    assert abs(diff - read("plans/V-balanced.json")["check_effect"]) < 1e-12
    outcomes = read(series / "durability.json")["interruptions"]
    assert len(outcomes) == 4 and not any(r["failure"] for r in outcomes)
    return dict(check_n=len(cases), check_runs=len(runs), interruptions=len(outcomes), check_effect=diff)


def vi(curated):
    path = Path("corpus/results")
    s = audit(W / path)
    pin = read("sealed/prereg.json")["studies"]["VI"]
    assert sha(path / "selection.json") == pin["selection"]
    assert sha("js_eval/results/calibration.json") == pin["controls_sha256"]
    assert sha("js_eval/results/abstain.json") == pin["refusal"]
    calibration = read("js_eval/results/calibration.json")
    assert calibration["manifest_sha256"] == pin["grade_sha256"]
    assert calibration["docker_image"] == read("sealed/prereg.json")["environment"]["node"]
    receipts = read(path / "receipts.json")
    s["shared_owner_group_sizes"] = list(map(len, receipts["correlated_owner_sensitivity"]))
    check = Path("network/vi-check/tables")
    assert all(sha(check / name) == value for name, value in read(check / "manifest.json").items())
    seen = set()
    costs = Counter()
    for c in rows(check / "calls.jsonl"):
        r = c["result"]
        assert c["response"] and c["response"] not in seen
        seen.add(c["response"])
        assert r["effort"] == "xhigh" and r["model"] == c["requested_model"]
        assert r["format_valid"] and r["profile_match"] and r["status"] == "completed"
        costs[c["role"]] += Decimal(r["price"]["usd"])
    s["check_calls"] = len(seen)
    s["check_projected_charges"] = {k: str(v) for k, v in costs.items()}
    if not curated:
        return s
    tasks = {}
    for item in read(path / "index.json"):
        case = item["case"]
        assert re.fullmatch(r"vi-[0-9]{3}", case)
        file = Path("corpus/private/tasks") / case / "task.json"
        assert sha(file) == item["task_sha256"]
        task = read(file)
        tasks[case] = task
        assert set(task) == {"case", "family", "split", "editable", "files", "requirement", "history", "test_argv"}
        assert all(task[k] == item[k] for k in ("case", "family", "split"))
        assert all(set(e) == {"at", "evidence", "text"} for e in task["history"])
        timeline = [e["at"] for e in task["history"]]
        assert timeline == sorted(timeline)
        text = "\n".join([task["requirement"], *(r["text"] for r in task["history"])])
        assert not re.search(r"(?mi)^\s*(?:diff --git|@@ |\+\+\+ )|https?://|github\.com|"
                             r"\b(correct (?:file|patch|fix)|future (?:commit|patch)|apply this patch|fixed by|"
                             r"answer key|future[_ ]test|next revision|solution:|reference (?:impl|patch)|"
                             r"hidden (?:case|test)|test[_ ]oracle|after (?:the )?fix)\b", text)
    assert list(similarities(tasks)) == receipts["similarity"]
    final = [t for t in tasks.values() if t["split"] == "final"]
    s["curated"] = dict(checked=len(tasks), similarities=len(receipts["similarity"]),
                        max_masked=max(r["masked"] for r in receipts["similarity"]),
                        max_literal=max(r["literal"] for r in receipts["similarity"]),
                        one_editable=sum(len(t["editable"]) == 1 for t in final),
                        named_editables=sum(any(k in t["requirement"] for k in t["editable"]) for t in final),
                        unique_evidence=len({e["evidence"] for t in tasks.values() for e in t["history"]}))
    return s


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--curated", action="store_true")
    args = cli.parse_args()
    if not __debug__:
        raise SystemExit("Assertions required")
    print(json.dumps(dict(seal=seal(), I=i(), II=ii(), III=iii(), IV=iv(), V=v(), VI=vi(args.curated)),
                     indent=2, sort_keys=True))
