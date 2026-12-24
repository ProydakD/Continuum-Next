"""Автономный пересчёт по назначениям, включая потерянные. Один проект, без bootstrap."""
from __future__ import annotations

from collections import Counter
import json
from math import ceil, isfinite
import re

from .journal import digest, file_hash, read, wire


ARMS = ("none", "B2", "S0", "N1")
FILES = ("plan.json", "assignments.json", "trials.jsonl", "judgments.jsonl")
COUNTERS = ("input_tokens", "cached_input_tokens", "output_tokens", "cost_usd", "wait_seconds", "calls")


def counters(usage):
    row = usage if usage is not None else {"source": None}
    if not isinstance(row, dict) or row.keys() - {*COUNTERS, "source"}:
        raise ValueError("unexpected counter fields")
    if usage is not None and not re.fullmatch(r"[a-zA-Z0-9._-]{1,48}", row.get("source") or ""):
        raise ValueError("usage needs a source label")
    out = {k: row.get(k) for k in COUNTERS}
    for k, v in out.items():
        if v is None:
            continue
        if type(v) not in (int, float) or not isfinite(v) or v < 0:
            raise ValueError("invalid counter")
        if k not in ("cost_usd", "wait_seconds") and type(v) is not int:
            raise ValueError("invalid count")
    if (out["cached_input_tokens"] or 0) > (out["input_tokens"] or 0):
        raise ValueError("cache is part of input, not additional usage")
    return dict(out, source=row["source"], missing="нет счётчика для полей null" if None in out.values() else None)


def export(root, plan):
    public = root / "public"
    records = []
    for item in plan["assignments"]:
        path = root / "vault" / item["id"] / "verdict.json"
        if path.exists():
            records.append(read(path))
    for name in ("trial", "judgment"):
        (public / (name + "s.jsonl")).write_bytes("".join(wire(r[name]) + "\n" for r in records).encode())
    manifest = dict(plan_sha=digest(plan), recorded=[r["trial"]["id"] for r in records],
                    files={p: file_hash(public / p) for p in FILES})
    (public / "manifest.json").write_bytes((wire(manifest) + "\n").encode())


def validated(public, plan):
    manifest = read(public / "manifest.json")
    scheduled = plan["assignments"]
    if (digest(plan) != manifest["plan_sha"] or read(public / "assignments.json") != scheduled
            or any(file_hash(public / p) != manifest["files"][p] for p in FILES)):
        raise ValueError("hash mismatch")
    ids = {a["id"] for a in scheduled}
    if len(ids) != len(scheduled) or not ids.issuperset(manifest["recorded"]):
        raise ValueError("invalid assignments")
    for step in range(1, 2 if plan["dev"] else 7):
        group = [a for a in scheduled if a["step"] == step]
        if (Counter(a["strategy"] for a in group) != Counter(ARMS)
                or any(len({a[k] for a in group}) != 1 for k in
                       ("family", "input_sha", "case_sha", "panels_sha", "solvable", "stale_risk"))):
            raise ValueError("broken block")
        pair = [a for a in group if a["strategy"] in ("S0", "N1")]
        if any(pair[0][k] != pair[1][k] for k in ("snapshot_sha", "history_sha", "prefix_sha", "candidates")):
            raise ValueError("different planner inputs")
    if len(scheduled) != (4 if plan["dev"] else 24):
        raise ValueError("wrong number of assignments")

    def rows(name):
        items = [json.loads(line) for line in (public / name).read_bytes().splitlines()]
        by_id = {r["id"]: r for r in items}
        if len(items) != len(by_id) or list(by_id) != manifest["recorded"]:
            raise ValueError("missing or duplicate outcome")
        return by_id

    trials = rows("trials.jsonl")
    judgments = rows("judgments.jsonl")
    for a in scheduled:
        tag = a["id"]
        if any(i >= a["input_step"] for i in a["history_steps"]):
            raise ValueError("future observation")
        if tag not in trials:
            yield dict(a, correct=False, failure="missing", usage=counters(None))
            continue
        t, j = trials[tag], judgments[tag]
        usage = t["usage"]
        normalized = counters(None if usage["source"] is None else {k: v for k, v in usage.items() if k != "missing"})
        steps = [e for e in t["events"] if "error" not in e]
        probes = [e for e in steps if e["args"][0] == "probe"]
        if (normalized != usage or len(probes) > 1 or j["required_refusal"] == a["solvable"]
                or (probes and (probes[0]["args"][1] != t["choice"] or probes[0]["outcome"] != t["outcome"]))
                or (j["correct"] and (t["session_status"] != "complete" or not steps or not j["probe_verified"]
                                      or steps[-1].get("completion") != t["completion"]))
                or (j["correct"] and not a["solvable"] and not j["justified_block"])):
            raise ValueError("inconsistent action or usage")
        if (t["plan_sha"] != digest(plan) or t["plan_sha"] != j["plan_sha"] or j["trial_sha"] != digest(t)
                or t["series"] != plan["series"] or t["runner"] != plan["runner"]
                or any(t[k] != v for k, v in a.items()) or t["calls"] != len(t["events"])
                or t["calls"] > plan["budget"]["calls"] or t["choice"] not in [None, *a["candidates"]]
                or not plan["prepared"] <= t["start"] <= t["received"] <= t["judged"]
                or t["elapsed_seconds"] != t["judged"] - t["start"]
                or not 0 <= t["judge_seconds"] <= t["operator_seconds"] <= t["elapsed_seconds"]
                or any(not t["start"] <= e["start"] <= e["end"] <= t["received"] for e in t["events"])
                or j["correct"] != (j["failure"] is None)
                or (j["correct"] and a["solvable"] and not (j["accepted"] and j["basis"] and j["tests_pass"]))
                or (j["correct"] and not a["solvable"] and (t["action"] != "block" or j["accepted"]))):
            raise ValueError("inconsistent observation")
        yield dict(t, **j)


def total(rows, key):
    group = [r.get(key) if key not in COUNTERS else r["usage"][key] for r in rows]
    return None if None in group else sum(group)


def per(value, n):
    return value / n if n and value is not None else None


def summarize(rows):
    solved = sum(r["correct"] and r["solvable"] for r in rows)
    elapsed = sorted(r["elapsed_seconds"] for r in rows if "elapsed_seconds" in r)
    counts = {k: sum(bool(r.get(k)) for r in rows) for k in (
        "solvable", "correct", "stale_risk", "stale_used", "stale_attempt", "stale_prevented",
        "recommendation_error", "wrong_accept", "accepted", "recommendation", "advice_diverged")}
    measured = {k: sum(r["usage"][k] is not None for r in rows) for k in COUNTERS}
    usage = {k: total(rows, k) for k in COUNTERS}
    tokens = (usage["input_tokens"] + usage["output_tokens"]
              if None not in (usage["input_tokens"], usage["output_tokens"]) else None)
    seconds = (sum(elapsed) + total(rows, "memory_seconds") + total(rows, "preparation_seconds")
               if len(elapsed) == len(rows) else None)
    return dict(counts, n=len(rows), evaluated=len(elapsed), solved=solved, required_refusals=len(rows)-counts["solvable"],
                correct_refusals=counts["correct"] - solved, usage=usage, coverage=measured,
                setup_seconds=total(rows, "preparation_seconds") + total(rows, "memory_seconds"),
                wall_seconds=sum(elapsed) if len(elapsed) == len(rows) else None,
                judge_seconds=total(rows, "judge_seconds"), failures=Counter(r["failure"] for r in rows if r["failure"]),
                success_rate=per(solved, counts["solvable"]), tokens=tokens, seconds=seconds,
                tokens_per_success=per(tokens, solved), tokens_per_assignment=per(tokens, len(rows)),
                seconds_per_success=per(seconds, solved), usd_per_success=per(usage["cost_usd"], solved),
                tools=sum(r.get("calls", 0) for r in rows), reads=sum(r.get("reads", 0) for r in rows),
                repeats=sum(r.get("repeats", 0) for r in rows),
                blocked_retries=sum(r.get("blocked_retries", 0) for r in rows),
                wall={str(p): elapsed[ceil(p / 100 * len(elapsed))-1] if elapsed else None for p in (50, 95)})


def compare(groups):
    n1, s0 = groups["N1"], groups["S0"]
    pairs = [dict(step=n["step"], delta=int(n["correct"]) - int(s["correct"]), n1=n["id"], s0=s["id"])
             for n, s in zip(n1, s0) if n["solvable"]]
    cumulative = []
    for step in range(1, len(n1) + 1):
        n, s = summarize(n1[:step]), summarize(s0[:step])
        quality = n["correct"] >= s["correct"] and n["solved"] >= s["solved"] and not n["wrong_accept"]
        item = {"step": step}
        for resource in ("seconds", "tokens"):
            key = resource + "_per_success"
            item[resource] = (quality and n[key] < s[key]) if n[key] is not None and s[key] else None
        cumulative.append(item)
    breakeven = {k: next((i + 1 for i in range(len(n1)) if all(r[k] for r in cumulative[i:])), None)
                 for k in ("seconds", "tokens")}
    return dict(wins=sum(p["delta"] > 0 for p in pairs), losses=sum(p["delta"] < 0 for p in pairs),
                ties=sum(p["delta"] == 0 for p in pairs), pairs=pairs, cumulative=cumulative, breakeven=breakeven,
                difference_pp=per(100 * sum(p["delta"] for p in pairs), len(pairs)))


def recount(public, *, expected_sha=None):
    plan = read(public / "plan.json")
    if expected_sha and digest(plan) != expected_sha:
        raise ValueError("not the preregistered plan")
    rows = list(validated(public, plan))
    groups = {arm: sorted((r for r in rows if r["strategy"] == arm), key=lambda r: r["step"]) for arm in ARMS}
    metrics = dict(plan_sha=digest(plan), missing=[r["id"] for r in rows if r["failure"] == "missing"],
                   arms={k: summarize(v) for k, v in groups.items()}, primary=compare(groups),
                   preparation_seconds=plan["preparation_seconds"])
    category = "Тренировка, не результат P5" if plan["dev"] else "Назначения читателей"
    lines = ["# P5 · учебные срезы Continuum Next", "", f"{category}: {plan['series']}, {plan['runner']}.",
             f"Открытый контур; один проект; пропущено: {len(metrics['missing'])}/{len(rows)}. "
             "Не оценка живой разработки и не доказательство превосходства.", "",
             "|Режим|Оценено|Решено|Обязательные отказы|Верно|Устарело|Повторы|с/успех|ток./успех|USD/успех|",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for arm, m in metrics["arms"].items():
        ratios = [f"{m[a]}/{m[b]}" for a, b in (("evaluated", "n"), ("solved", "solvable"),
                  ("correct_refusals", "required_refusals"), ("correct", "n"), ("stale_used", "stale_risk"))]
        values = [wire(round(m[k], 4)) if m[k] is not None else "null"
                  for k in ("repeats", "seconds_per_success", "tokens_per_success", "usd_per_success")]
        lines.append("|" + "|".join([arm, *ratios, *values]) + "|")
    primary = metrics["primary"]
    lines.extend(["", f"N1 против S0 на решаемых: +{primary['wins']}, −{primary['losses']}, "
                  f"равны {primary['ties']}; Δ {primary['difference_pp']} п.п. "
                  f"Устойчивая окупаемость по шагам: {wire(primary['breakeven'])}.", "",
                  "|Режим|CLI|read|Подготовка, с|p50/p95, с|Судья, с|Вход/выход/цена: покрытие|",
                  "|---|---|---|---|---|---|---|"])
    for arm, m in metrics["arms"].items():
        wall = "/".join(str(round(t, 3)) if t is not None else "null" for t in m["wall"].values())
        coverage = ", ".join(f"{m['coverage'][k]}/{m['n']}" for k in ("input_tokens", "output_tokens", "cost_usd"))
        lines.append(f"|{arm}|{m['tools']}|{m['reads']}|{m['setup_seconds']:.3f}|{wall}|"
                     f"{round(m['judge_seconds'], 3) if m['judge_seconds'] is not None else 'null'}|{coverage}|")
    lines.extend(["", "Пары N1 / S0 (ID из trials.jsonl; +1 — выигрыш, −1 — проигрыш):", ""])
    for pair in primary["pairs"]:
        lines.append(f"- шаг {pair['step']}: {pair['n1']} / {pair['s0']} → {pair['delta']:+d}")
    lines.extend(["", "Время от выдачи до вердикта включает ожидание, инструменты и судью. Для расчёта "
                  "на успех добавлена подготовка; отдельно считать вложенные интервалы повторно нельзя. "
                  "null — нет счётчика, неполное покрытие, недоказанная окупаемость или ноль успехов. "
                  "CLI — только команды стенда, не все вызовы модели.", "",
                  f"Пересчёт: `python -B -X utf8 -m experiments.cn_sessions recount <папка отчёта> "
                  f"--plan-sha {digest(plan)}`.", ""])
    (public / "metrics.json").write_bytes((wire(metrics) + "\n").encode())
    (public / "REPORT.md").write_bytes("\n".join(lines).encode())
    return metrics
