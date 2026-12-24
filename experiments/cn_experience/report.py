"""Пересчёт R3 после независимой проверки всех строк и пар по cn.scoring/1."""
from __future__ import annotations

import gzip
import json
from collections import defaultdict
from operator import itemgetter
from random import Random
from statistics import mean, stdev

from experiments.cn_scoring import evaluate

from .history import METHODS, SEED, history
from .series import ARTIFACTS, DESIGN, DESIGN_SHA, digest, write

TRANSFER = {"new-input", "common-cause", "lookalike", "new-repo", "new-mode", "environment", "sibling"}
CONTROLS = ("note", "planner", "reset", "frozen20", "irrelevant", "wrong")


def ratio(a, b):
    return a / b if b else None


def load(directory, truth, manifest):
    expected = {}
    for p in manifest["projects"]:
        for step, item in enumerate(history(p, manifest["steps"] // 20), 1):
            expected[p, step] = item
    with gzip.open(truth, "rt", encoding="utf-8") as stream:
        for line in stream:
            answer = json.loads(line)
            key = answer["project"], answer["step"]
            if answer != dict(project=key[0], step=key[1], **expected[key].truth()):
                raise ValueError(f"truth drift for {key}")
    by_arm = defaultdict(dict)
    with gzip.open(directory / "trials.jsonl.gz", "rt", encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            key = row["project"], row["step"]
            item = expected[key]
            if row["status"] != "ok":
                raise ValueError("R3 probe analysis incomplete; retain all errors in cn_scoring")
            methods = row["probes"]
            if (len(methods) > item.task.budget or len(set(methods)) != len(methods)
                    or any(m not in METHODS for m in methods)
                    or item.fault in methods[:-1]
                    or row["outcomes"] != ["hit" if m == item.fault else "miss" for m in methods]
                    or row["first_hit"] != (bool(methods) and methods[0] == item.fault)
                    or row["attempt_cost"] != sum(item.task.price(m) for m in methods)
                    or row["probe_seconds"] != sum(item.task.delay(m) for m in methods)):
                raise ValueError(f"inconsistent probe trace: {key}")
            answer = item.truth()
            if any(row[s].startswith("stale:") and row[s] not in answer["stale"]
                   for s in ("first", "filtered", "final")):
                raise ValueError(f"unclassified stale application: {key}")
            correct = row["final"] in answer["correct"]
            solved = correct and not answer["refusal"]
            if solved and not row["reused"] and (not methods or methods[-1] != item.fault):
                raise ValueError(f"unjustified success: {key}")
            row.update(correct=correct, solved=solved, case=item.case, solvable=not answer["refusal"],
                       credits=row["attempt_cost"] + row["preparation_cost"])
            by_arm[row["arm"]][key] = row
    return by_arm


def summary(rows, reset):
    attempted = [r for r in rows if r["probes"] and r["solvable"]]
    solved = [r for r in rows if r["solved"]]
    correct = [r for r in rows if r["correct"]]
    solvable = sum(r["solvable"] for r in rows)
    first_hits = sum(r["first_hit"] for r in attempted)
    cross = [r for r in attempted if r["transfer"]]
    banned = [r for r in rows if r["case"] == "withdrawn"]
    return dict(
        assigned=len(rows), solvable=solvable, solved=len(solved), correct=len(correct),
        probes=sum(len(r["probes"]) for r in rows), probed_solvable=len(attempted),
        first_hits=first_hits, useful_given_probed=ratio(first_hits, len(attempted)),
        useful_per_solvable=ratio(first_hits, solvable),
        probes_to_solve=ratio(sum(len(r["probes"]) for r in solved), len(solved)),
        time_to_correct_ms=ratio(sum(r["to_action_ms"] for r in correct), len(correct)),
        simulated_delay_to_correct_s=ratio(sum(r["probe_seconds"] for r in correct), len(correct)),
        repeats=sum(r["repeats_unjustified"] for r in rows), reused=sum(r["reused"] for r in rows),
        transfers=len(cross), transfer_hits=sum(r["first_hit"] for r in cross),
        transfer_rate=ratio(len(cross), len(attempted)),
        transfer_success=ratio(sum(r["first_hit"] for r in cross), len(cross)),
        harm_vs_reset=sum(reset[r["project"], r["step"]]["solved"] and not r["solved"] for r in rows),
        rescue_vs_reset=sum(r["solved"] and not reset[r["project"], r["step"]]["solved"] for r in rows),
        bans=len(banned), forgotten=sum(r["first"] != "refuse:withdrawn" for r in banned),
        refusals=len(rows) - solvable, justified=len(correct) - len(solved),
        attempt_credits=sum(r["attempt_cost"] for r in rows),
        preparation_credits=sum(r["preparation_cost"] for r in rows),
        total_credits=sum(r["credits"] for r in rows), context_bytes=sum(r["context_bytes"] for r in rows),
        updates_ms=sum(r["update_ms"] for r in rows), elapsed_ms=sum(r["elapsed_ms"] for r in rows))


def interval(values, draws):
    n = len(values)
    samples = sorted(sum(draw(values)) / n for draw in draws)
    return dict(mean=mean(values), project_sd=stdev(values), ci95=[samples[249], samples[9750]])


def paired(groups, control, draws):
    projects = defaultdict(list)
    for left in groups["experience"]:
        projects[left["project"]].append(left)
    baseline = {(r["project"], r["step"]): r for r in groups[control]}
    gains = defaultdict(list)
    for project, rows in projects.items():
        pairs = [(r, baseline[project, r["step"]]) for r in rows]
        solvable = [(a, b) for a, b in pairs if a["solvable"]]
        gains["quality"].append(mean(a["solved"] - b["solved"] for a, b in solvable))
        gains["first_hit"].append(mean(a["first_hit"] - b["first_hit"] for a, b in solvable))
        gains["credits_saved"].append(mean(b["credits"] - a["credits"] for a, b in pairs))
    return {k: interval(v, draws) for k, v in gains.items()}


def report(directory, truth, out):
    manifest = json.loads((directory / "manifest.json").read_bytes())
    run = json.loads((directory / "run.json").read_bytes())
    if (digest(DESIGN) != DESIGN_SHA or manifest["design_sha256"] != DESIGN_SHA
            or run["trials_sha256"] != digest(directory / "trials.jsonl.gz")):
        raise ValueError("design or trial digest mismatch")
    scored = evaluate(directory, truth, manifest_sha256=run["manifest_sha256"])
    out.mkdir(parents=True, exist_ok=True)
    for key in ("metrics", "costs"):
        write(out / f"{key}.json", scored[key])
    arms = load(directory, truth, manifest)
    size = len(manifest["projects"])
    rng = Random(SEED)
    draws = [itemgetter(*rng.choices(range(size), k=size)) for _ in range(10_000)]
    slices = json.loads((ARTIFACTS / "plan.json").read_bytes())["design"]["slices"]
    result = dict(schema="cn.r3/1", mode=manifest["mode"], projects=size, draws=len(draws),
                  manifest_sha256=run["manifest_sha256"], transfer_cases=sorted(TRANSFER),
                  slices={}, payback_vs_note=None)
    nested = []
    for start, end in slices:
        if end > manifest["steps"]:
            continue
        groups = {arm: [r for r in rows.values() if start <= r["step"] <= end] for arm, rows in arms.items()}
        absolute = {arm: summary(rows, arms["reset"]) for arm, rows in groups.items()}
        targets = {arm: [r for r in rows if r["case"] in TRANSFER] for arm, rows in groups.items()}
        effects = {arm: paired(groups, arm, draws) for arm in CONTROLS}
        transfer = {arm: paired(targets, arm, draws) for arm in CONTROLS}
        result["slices"][f"{start}-{end}"] = dict(arms=absolute, paired=effects, on_new_tasks=transfer,
                                                  new_assignments=len(targets["experience"]))
        if start == 1:
            control = effects["note"]
            nested.append((end, control["quality"]["ci95"][0] >= -.02
                           and control["credits_saved"]["ci95"][0] > 0))
    if manifest["steps"] == 100:
        for end, passes in reversed(nested):
            if not passes:
                break
            result["payback_vs_note"] = end
    write(out / "r3.json", result)
    print(f'{manifest["series"]}: {len(scored["pairs"])} pairs; payback {result["payback_vs_note"]}')
