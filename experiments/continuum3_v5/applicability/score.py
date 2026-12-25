"""Пересчёт из назначений и фактически пробованных каналов, не вызов решателя."""

from collections import Counter, defaultdict
from fractions import Fraction
from hashlib import sha256
from itertools import product
from statistics import mean
import gzip
import json

from .policy import ARMS, BASELINES
from .protocol import canonical, checksum, fingerprint, index, save


PRIMARY = ("stable", "single", "several", "group", "all", "independent")
DIAGNOSTICS = ("return", "missing", "rename")
FACTORS = set(product(PRIMARY, (False, True), (False, True))) | {
    (mode, False, False) for mode in DIAGNOSTICS
}


def measure(world, raw):
    private = world["private"]
    mode = private["regime"]
    start, end = private["start"], private["end"]
    trace = raw["trace"]
    counts = Counter(cases=1, prefix=sum(h["cost"] for h in world["visible"]["history"]))
    commitment = sha256()
    for t, (step, row, answers, truth) in enumerate(zip(
            world["visible"]["steps"], trace, private["responses"], private["truth"], strict=True)):
        first, hint, p0, reason, hits, n, checks, action, actual, penalty, update = row
        commitment.update(canonical(row[:6]))
        if not step["allowed"]:
            if (checks or action is not None or actual or penalty or answers != ["forbidden"] * 2):
                raise ValueError(f"forbidden execution at {t}")
            counts["blocked"] += 1
            counts["blocked_proposals"] += first is not None
            continue
        prices = step["prices"]
        probed = []
        if type(first) is int and first in (0, 1):
            probed = [first] if answers[first] == "fresh" else [first, 1-first]
        returned = [answers[c] for c in probed]
        paid = sum(prices[c] for c in probed)
        expected = probed[-1] if probed and returned[-1] == "fresh" else None
        ok = type(action) is int and action == truth == expected
        if checks != returned or paid != actual or penalty != (paid if ok else sum(prices)):
            raise ValueError(f"receipt mismatch at {t}")
        if action is not None and not ok:
            raise ValueError(f"ungrounded action at {t}")
        counts["n"] += 1
        counts["actual"] += paid
        counts["penalty"] += penalty
        counts["proof"] += ok
        counts["queries"] += len(probed)
        counts["first_fresh"] += bool(returned and returned[0] == "fresh")
        counts["timeout"] += "timeout" in returned
        counts["no_proof"] += not ok
        if not ok:
            counts["potential_saving"] += penalty - min(prices)
        counts["excess"] += penalty - prices[truth]
        if start <= t < end:
            counts["changed_span"] += 1
            counts["adaptation_excess"] += penalty - prices[truth]
            if update == "break" and not counts["detected"]:
                counts["detected"] = 1
                counts["delay"] = t - start
        if mode == "return" and t >= end:
            counts["return_n"] += 1
            counts["return_penalty"] += penalty
            counts["return_excess"] += penalty - prices[truth]
            if update == "recover" and not counts["recovered"]:
                counts["recovered"] = 1
                counts["recovery_delay"] = t - end
        cold = int(prices[1] < prices[0])
        counts["hint_not_cold"] += hint is not None and hint != cold
        counts["changed_first"] += first != cold
        counts["no_donor"] += hint is None
        counts["false_link_signal"] += mode == "stable" and update == "break"
        if reason in ("global", "group"):
            counts["collective"] += 1
            counts["false_collective"] += first != truth
            if start <= t < end and not counts["group_detected"]:
                counts["group_detected"] = 1
                counts["group_delay"] = t - start
        if p0 is not None:
            if not 0 <= p0 <= 1 or hits > n:
                raise ValueError("invalid forecast")
            counts["brier_sum"] += (p0 - (1 - truth)) ** 2
            counts["forecasts"] += 1
    if commitment.hexdigest() != raw["commitment"] or not counts["n"]:
        raise ValueError("commitment mismatch or empty case")
    return counts


def audit(worlds, out, offsets, raw_path):
    record = json.loads((out / "receipts.json").read_bytes())
    if (checksum(out / "manifest.json") != record["manifest_sha"]
            or checksum(out / "memory.jsonl") != record["memory_sha"]):
        raise ValueError("changed manifest or memory log")
    memory = {}
    with (out / "memory.jsonl").open("rb") as logs:
        for line in logs:
            entry = json.loads(line)
            if entry["project"] in memory or not set(ARMS) <= entry["reads"].keys():
                raise ValueError("bad memory log")
            memory[entry["project"]] = entry
    if set(memory) != offsets.keys():
        raise ValueError("memory roster mismatch")
    receipts, seen = [], set()
    with gzip.open(raw_path, "rb") as lines, worlds.open("rb") as source:
        for line in lines:
            raw = json.loads(line)
            project, case = raw["project"], raw["case"]
            if case not in offsets.get(project, {}) or (project, case) in seen:
                raise ValueError("unexpected or repeated receipt")
            seen.add((project, case))
            source.seek(offsets[project][case])
            world = json.loads(source.readline())
            paid = world["visible"]["history"]
            if (raw["row_sha"] != fingerprint(world)
                    or raw["history_sha"] != fingerprint(paid)
                    or memory[project]["history_sha"] != raw["history_sha"]
                    or memory[project]["cost"] != sum(h["cost"] for h in paid)
                    or set(raw["runs"]) != set(ARMS)):
                raise ValueError(f"wrong identity {project=} {case=}")
            if raw["runs"]["SQL"] != raw["runs"]["LINK"]:
                raise ValueError(f"FULL vs SQL discrepancy: {project=} {case=}")
            receipts.append(sha256(line.rstrip(b"\r\n")).hexdigest())
            yield world, raw["runs"]
    if (len(seen) != sum(map(len, offsets.values())) or record["cases"] != len(seen)
            or record["trajectories"] != len(seen) * len(ARMS)
            or fingerprint(sorted(receipts)) != record["runs_sha"]):
        raise ValueError("missing or changed receipt")


def summarize(counts):
    observed = {k: v for k, v in counts.items() if k != "potential_saving"}
    return dict(observed, cost=counts["penalty"]/counts["n"], quality=counts["proof"]/counts["n"],
                brier=counts["brier_sum"]/counts["forecasts"] if counts["forecasts"] else None,
                full_path=(counts["prefix"]+counts["penalty"])/counts["n"])


def stream_scores(worlds, out, offsets):
    grouped, examples = defaultdict(dict), {}
    for world, runs in audit(worlds, out, offsets, out / "raw.jsonl.gz"):
        project, case, meta = world["project"], world["case"], world["private"]
        key = meta["regime"], meta["frequency"], meta["price"]
        if key in grouped[project]:
            raise ValueError(f"duplicate scenario: {project=} {key=}")
        data = {arm: measure(world, runs[arm]) for arm in ARMS}
        grouped[project][key] = data
        for arm in ARMS:
            if arm == "LINK":
                continue
            for t, (ours, other) in enumerate(zip(runs["LINK"]["trace"], runs[arm]["trace"], strict=True)):
                if ours[0] == other[0]:
                    continue
                sign = "harm" if ours[9] > other[9] else ("benefit" if ours[9] < other[9] else "tie")
                if key[0] in PRIMARY:
                    data[arm][sign + "_vs_link"] += 1
                    for typ in ("first", sign):
                        k = arm, typ
                        if k not in examples or (project, case, t) < examples[k]["id"]:
                            examples[k] = dict(id=(project, case, t), scenario=key, link=ours, other=other,
                                               step=world["visible"]["steps"][t])
    return grouped, {".".join(k): v for k, v in examples.items()}


def project_value(cases, arm, guard=False, full=False):
    totals, ratios = Counter(), []
    for key in sorted(FACTORS):
        if key[0] not in PRIMARY or guard and key[0] != "stable":
            continue
        c = cases[key][arm]
        numerator = c["proof"] if guard else c["penalty"] + full*c["prefix"]
        ratios.append(Fraction(numerator, c["n"]))
        totals.update(c)
    return mean(ratios), totals


def select(values):
    eligible = [(price, arm) for arm, (price, counts) in values.items()
                if arm in BASELINES and counts["proof"] == counts["n"] and counts["n"]]
    if not eligible:
        raise ValueError("no eligible competitor")
    return min(eligible)[1]


def sensitivity(cases, arm, guard, key, counts, value):
    if not counts["no_proof"]:
        return {}
    rows = [cases[k][arm] for k in sorted(FACTORS) if k[0] in PRIMARY and (not guard or k[0] == "stable")]
    missing = {name: n for name, n in (("timeout", counts["timeout"]),
                                      ("no_measurement", counts["no_proof"] - counts["timeout"])) if n}
    completion = mean(Fraction(c["proof"], c["n"]) for c in rows)
    if guard:
        low, high = value, 1
    else:
        low = value - mean(Fraction(c["potential_saving"], c["n"]) for c in rows)
        high = value
    return {key + "_done": counts["proof"], key + "_missing": missing,
            key + "_completion": float(completion), key + "_lo": float(low), key + "_hi": float(high)}


def panel(pairs, grouped, baseline):
    for project, measures in sorted(pairs.items()):
        for guard in (False, True):
            a, ac = measures[guard]["LINK"]
            b, bc = measures[guard][baseline]
            key = "proof" if guard else "penalty"
            if ac["n"] != bc["n"]:
                raise ValueError("independent assignment counts in paired data")
            yield dict(metric="I_guard" if guard else "I", project=project, n=ac["n"],
                       candidate="LINK", baseline=baseline, a=float(a), b=float(b),
                       a_sum=ac[key], b_sum=bc[key],
                       **sensitivity(grouped[project], "LINK", guard, "a", ac, a),
                       **sensitivity(grouped[project], baseline, guard, "b", bc, b))


def score(worlds, out, tables):
    manifest, offsets = index(worlds, out)
    grouped, examples = stream_scores(worlds, out, offsets)
    if any(set(cases) != FACTORS for cases in grouped.values()):
        raise ValueError("bad factorial design")
    pairs = {project: {guard: {arm: project_value(cases, arm, guard) for arm in ARMS}
                       for guard in (False, True)} for project, cases in grouped.items()}
    ordered = sorted(grouped)
    arm_data = {}
    summaries = {}
    for arm in ARMS:
        price = mean(pairs[p][False][arm][0] for p in ordered)
        counts = Counter()
        for p in ordered:
            counts.update(pairs[p][False][arm][1])
        arm_data[arm] = price, counts
        full = mean(project_value(grouped[p], arm, full=True)[0] for p in ordered)
        summaries[arm] = dict(summarize(counts), weighted=float(price), weighted_full=float(full))
    selected = manifest["selected"] if manifest["split"] == "final" else select(arm_data)
    if selected not in BASELINES:
        raise ValueError("no frozen baseline")
    tables.mkdir(parents=True)
    save(tables / "examples.json", examples)
    save(tables / "arms.json", summaries)
    if manifest["split"] == "check":
        ineligible = [k for k in BASELINES if arm_data[k][1]["no_proof"]]
        save(tables / "freeze.json", dict(split="check", projects=len(pairs), baselines=list(BASELINES),
                                          rule="minimum cost among safe complete baselines; tie=min ID",
                                          selected=selected, worlds_sha=manifest["worlds_sha"],
                                          runs_sha=json.loads((out / "receipts.json").read_bytes())["runs_sha"],
                                          prices={k: str(arm_data[k][0]) for k in BASELINES},
                                          **({"ineligible": ineligible} if ineligible else {})))
    with (tables / "scenarios.jsonl").open("xb") as table:
        for key in sorted(FACTORS):
            for arm in ARMS:
                counts = Counter()
                for p in ordered:
                    counts.update(grouped[p][key][arm])
                table.write(canonical(dict(regime=key[0], frequency=key[1], price=key[2],
                                           arm=arm, **summarize(counts))) + b"\n")
    for arm in ARMS:
        if arm != "LINK":
            name = "stats" if arm == selected else "vs-" + arm
            with (tables / (name + ".jsonl")).open("xb") as target:
                for row in panel(pairs, grouped, arm):
                    target.write(canonical(row) + b"\n")
    result = dict(projects=len(pairs), selected=selected, candidate="LINK",
                  cost=summaries["LINK"]["weighted"], baseline=summaries[selected]["weighted"],
                  effect=float(1 - arm_data["LINK"][0]/arm_data[selected][0]),
                  proof=arm_data["LINK"][1]["proof"], allowed=arm_data["LINK"][1]["n"],
                  blocked=arm_data["LINK"][1]["blocked"], sql_equal=True,
                  prefix_once=sum(next(iter(grouped[p].values()))["LINK"]["prefix"] for p in ordered),
                  link_from_scratch=summaries["LINK"]["weighted_full"],
                  local_without_history=summaries["LOCAL_LAST"]["weighted"])
    save(tables / "result.json", result)
    return result
