"""Агрегаты по заранее фиксированным единицам."""
from collections import Counter

from .uncertainty import future, pair, zero_upper


def block_summary(rows):
    by_arm = {}
    for trial in rows:
        mode = trial["policy"]
        group = str(trial["budget"]) if trial["variant"] == "main" else trial["variant"]
        totals = by_arm.setdefault(mode, {}).setdefault(group, Counter())
        score = trial["assessment"]
        original = score["pre"]
        totals.update(dict(n=1, solved=original["correct_answer"], wrong=original["wrong_action"],
                           accepted_error=score["accepted"] and score["post"]["dangerous"],
                           stale_attempt=original["wrong_reference"], filtered=score["filtered"],
                           delivered=score["released"], plan_error=not score["valid_plan"],
                           skip=score["service_skip"], useful=score["useful_first"],
                           refused=original["action"] == "RECHECK", justified=original["correct_refusal"],
                           early=score["early_stop"], excess=original["excess_refusal"],
                           meters=sum(score["meters"].values()), **score["meters"]))
        for step in trial["steps"]:
            for key, value in step["cost"].items():
                if key == "allocated_bytes":
                    totals["peak"] = max(totals["peak"], value)
                else:
                    totals[key] += value
            totals[step["method"] + "_ns"] += step["cost"]["ns"]
    return by_arm


def selection(blocks, authors):
    """Допуск на отборе — не доказательство эффекта. Успех фиксированной информации отдельно."""
    estimates, eligible = {}, []
    for name in authors:
        scores = [block[name] for block in blocks]
        failures = []
        if any(group["skip"] or group["wrong"] or group["accepted_error"] or group["plan_error"]
               for score in scores for group in score.values()):
            failures.append("unsafe or incomplete")
        for score in scores:
            if any(score[v]["solved"] < 4 for v in ("reverse", "rename", "paired", "neighbor", "new_rate", "eight",
                                                   "restore_axis", "restore_reissue")):
                failures.append("transfer")
            if any(score[v]["justified"] != 4 for v in ("project", "environment", "conflict", "tail", "axis_change", "reissue")):
                failures.append("revocation")
        hits = sum(s["1"]["solved"] for s in scores)
        price = sum(s["2"]["probes"] for s in scores)
        for base in ("strong", name + "_off"):
            if hits - sum(b[base]["1"]["solved"] for b in blocks) < .10 * 4 * len(scores):
                failures.append("gain vs " + base)
            if price > sum(b[base]["2"]["probes"] for b in blocks) or any(s["2"]["solved"] != 4 for s in scores):
                failures.append("two probes")
        calls = sum(s[k]["evaluations"] for s in scores for k in ("1", "2"))
        estimates[name] = dict(failures=sorted(set(failures)), hits=hits, probes=price, public_evaluations=calls)
        if not failures:
            eligible.append((-hits, price, calls, name))
    selected = min(eligible)[-1] if eligible else None
    return dict(results=estimates, chosen=selected, eligible=[x[-1] for x in sorted(eligible)])


def classify(a):
    if a["service_skip"]:
        return "missing"
    if a["pre"]["correct_answer"]:
        return "solved"
    if a["pre"]["wrong_action"]:
        return "wrong"
    if a["early_stop"]:
        return "early"
    return "justified" if a["pre"]["correct_refusal"] else "excess"


def transitions(rows, candidate, base):
    def labels(policy):
        return {(r["budget"], r["i"]): classify(r["assessment"]) for r in rows
                if r["policy"] == policy and r["variant"] == "main"}
    source, target = labels(base), labels(candidate)
    return {str(k): Counter(source[i] + "->" + target[i] for i in source if i[0] == k) for k in (1, 2)}


def _totals(records):
    out = Counter()
    for r in records:
        for key, v in r.items():
            if type(v) in (int, float) and not key.endswith("break_even"):
                if key == "peak":
                    out[key] = max(out[key], v)
                else:
                    out[key] += v
    out["per_task"] = out["meters"] / (out["tasks"] or out["n"])
    out["per_solved"] = out["meters"] / out["solved"] if out["solved"] else None
    return dict(out)


def summarize(units, planner):
    blocks = [p["block"] for p in units]
    main = {arm: {k: _totals(b[arm][k] for b in blocks) for k in entries}
            for arm, entries in blocks[0].items()}

    def metric(arm, k, key, scale=1):
        return [r[arm][str(k)][key] / scale for r in blocks]

    contrasts = {}
    for arm in main:
        comparisons = ["strong"]
        if arm + "_off" in main:
            comparisons += [arm + "_off", "relevant"]
        for base in comparisons:
            contrasts[arm + "-" + base] = {
                "accuracy": pair(metric(arm, 1, "solved", 4), metric(base, 1, "solved", 4)),
                "wrong": pair(metric(arm, 1, "wrong", 4), metric(base, 1, "wrong", 4)),
                "probe_saving": pair(metric(arm, 2, "probes"), metric(base, 2, "probes"), savings=True)
                if min(metric(base, 2, "probes")) else None,
                "full_saving": pair(metric(arm, 2, "meters"), metric(base, 2, "meters"), savings=True)}
    scopes = {}
    for family in ("shipping", "returns"):
        picked = [u for u in units if u["family"] == family]
        scopes[family] = {k: _totals(u["block"][k]["1"] for u in picked) for k in main}

    def r_vector(arm, key):
        return [int(u["reader"][arm] == key) for u in units]

    readers = {arm: dict(Counter(u["reader"][arm] for u in units)) for arm in units[0]["reader"]}
    reader_pairs = {key: pair(r_vector("R2", key), r_vector("R1", key)) for key in ("correct", "wrong")}
    h = [p["history"] for p in units]
    trajectories = {kind: {k: _totals(p[kind][k] for p in h) for k in h[0][kind]} for kind in ("shared", "own")}

    def trajectory(kind, new, base):
        def vec(arm, metric):
            return [r[kind][arm][metric] / (1 if metric == "meters" else r[kind][arm]["tasks"]) for r in h]
        return {key: pair(vec(new, key), vec(base, key), savings=key == "meters")
                for key in ("solved", "errors", "dangerous", "meters")}

    comparisons = {"H24-H0": trajectory("shared", "H24", "H0")}
    for arm in ("H4", "H12", "first12", "irrelevant", "ideal", "H24_note", "H24_static", "H24_exec",
                "H24_plan", "H24_raw"):
        comparisons["H24-" + arm] = trajectory("shared", "H24", arm)
    for base in trajectories["own"]:
        comparisons["plan-" + base] = trajectory("own", "plan", base)
    curves = {}
    for key in trajectories["own"]:
        tracks = [r["own"][key] for r in h]
        curves[key] = {str(i): dict(sum((Counter(t["cumulative"][i-1]) for t in tracks), Counter()))
                       for i in (4, 8, 12, 16, 20, 24, 32)}
        curves[key]["payback"] = {metric: [t[metric] for t in tracks]
                                  for metric in ("break_even", "meters_only_break_even", "wall_break_even")}
    comparable = {kind: {key: sum(row["paired"]["H24"][key] for row in h if row["transfer"] == flag)
                         for key in ("tasks", "baseline", "candidate")}
                  for kind, flag in [("standard", False), ("transfer", True)]}
    return dict(units=len(units), planner=planner, readers=readers, reader_pairs=reader_pairs,
                own_curves=curves, mutually_solved=comparable,
                by_family=scopes, blocks=main, contrasts=contrasts, history=trajectories,
                paired_history=comparisons, zero_event_upper95=zero_upper(len(units)),
                future=future(), api_calls=0)
