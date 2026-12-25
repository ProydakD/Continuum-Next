"""Автономное сведение квитанций. Единица пересэмплирования — пара зеркал."""

import json
import math
import random
from collections import Counter

from .judge import judge_ii
from .pilot_forms import LOCAL, MODES, require
from .pilot_plan import price, verify
from .pilot_queue import _resume

SEED = 4_022_612
DRAWS = 10_000


def _unique(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate key")
    return value


def _proposal(receipt):
    """Дословный выбор, без исправления ответов участника и повторных запросов."""
    if receipt is None:
        return "missing", None
    if receipt["status"] != "completed":
        return "incomplete", None
    if receipt["output_text"] is None:
        return "refusal", None
    try:
        value = json.loads(receipt["output_text"], object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        return "invalid", None
    if not (isinstance(value, dict) and set(value) == {"probe_id"}
            and isinstance(value["probe_id"], str)):
        return "invalid", None
    try:
        value["probe_id"].encode("utf-8")
    except UnicodeEncodeError:
        return "invalid", None
    return "submitted", value["probe_id"]


def _mcnemar(wins, losses):
    n = wins + losses
    tail = sum(math.comb(n, k) for k in range(min(wins, losses) + 1))
    return min(1.0, 2 * tail / 2**n)


def sensitivity(n=26):
    """Точная безусловная мощность при эффектах +10 п.п. и разных долях разногласий."""
    require(type(n) is int and 1 <= n <= 26, "invalid sensitivity sample")
    estimates = []
    for discordance in (0.1, 0.3, 0.5):
        p = (discordance + 0.1) / 2
        q = (discordance - 0.1) / 2
        power = 0.0
        for w in range(n + 1):
            for l in range(n - w + 1):
                if _mcnemar(w, l) <= 0.05:
                    power += (math.comb(n, w) * math.comb(n - w, l) * p**w * q**l
                              * (1 - discordance)**(n - w - l))
        estimates.append({"discordance": discordance, "power": power})
    return {"projects": n, "alpha": 0.05, "effect": 0.10, "two_sided": estimates}


def _bootstrap(differences):
    rng = random.Random(SEED)
    n = len(differences)
    values = sorted(sum(rng.choices(differences, k=n)) / n for _ in range(DRAWS))
    return [values[249], values[9749]]


def _paired(projects, baseline):
    full = [p["branches"]["FULL"] for p in projects]
    other = [p["branches"][baseline] for p in projects]
    differences = [int(a["solved"]) - int(b["solved"]) for a, b in zip(full, other)]
    n = len(projects)
    wins, losses = differences.count(1), differences.count(-1)
    complete = sum(not (a["missing"] or b["missing"]) for a, b in zip(full, other))
    left = sum(a["solved"] for a in full)
    right = sum(a["solved"] for a in other)
    # Оплаченные, но прерванные ответы не подтверждают нулевой эффект.
    measured = complete > 0
    return {
        "candidate": "FULL", "baseline": baseline, "n": n, "complete": complete,
        "full_solved": left, "baseline_solved": right,
        "wins": wins, "losses": losses, "ties": n - wins - losses,
        "both_solved": sum(a["solved"] and b["solved"] for a, b in zip(full, other)),
        "difference": (left - right) / n if measured else None,
        "ci95": _bootstrap(differences) if measured else None,
        "mcnemar_exact_two_sided": _mcnemar(wins, losses) if measured else None,
        "bounds_missing": [
            (left - sum(b["possible"] for b in other)) / n,
            (sum(a["possible"] for a in full) - right) / n,
        ],
    }


def _combine(pair):
    require([r["mirror"] for r in pair] == [0, 1], "lost or duplicated mirror")
    reused = pair[0]["slot_id"] == pair[1]["slot_id"]
    solved = all(row["solved"] for row in pair)
    require(not (reused and solved), "single answer solved both mirrors")
    if reused and all(row["valid"] for row in pair):
        require(sum(row["solved"] for row in pair) == 1, "shared answer inconsistency")
    return {
        "solved": solved, "correct_worlds": sum(r["solved"] for r in pair),
        "missing": any(r["technical_missing"] for r in pair),
        "received": sum(r["response_id"] is not None for r in pair),
        "possible": not reused and all(r["technical_missing"] or r["solved"] for r in pair),
        "flipped": all(r["valid"] for r in pair) and pair[0]["proposal"] != pair[1]["proposal"],
        "reused": reused,
    }


def _branches(rows, projects, costs):
    summaries = {}
    for mode in MODES:
        subset = [row for row in rows if row["branch"] == mode]
        pairs = [p["branches"][mode] for p in projects]
        unique = {row["slot_id"] for row in subset}
        paid = [costs[k] for k in sorted(unique) if k in costs]
        solved = sum(pair["solved"] for pair in pairs)
        usd = math.fsum(c["usd"] for c in paid)
        summaries[mode] = {
            "solved": solved, "eligible": len(projects), "solved_worlds": sum(
                row["solved"] for row in subset),
            "errors": sum(row["valid"] and not row["solved"] for row in subset),
            "outcomes": dict(Counter(row["outcome"] for row in subset)),
            "missing": sum(row["technical_missing"] for row in subset),
            "missing_pairs": sum(pair["missing"] for pair in pairs),
            "possible_pairs": sum(pair["possible"] for pair in pairs),
            "reused": sum(pair["reused"] for pair in pairs),
            "flipped": sum(pair["flipped"] for pair in pairs),
            "correct_flips": solved, "unique": len(unique), "receipts": len(paid),
            "input_tokens": sum(c["input_tokens"] for c in paid),
            "output_tokens": sum(c["output_tokens"] for c in paid),
            "seconds": sum(c["elapsed_ns"] for c in paid) / 10**9,
            "probe_cost": sum(row["cost"] for row in subset),
            "usd": usd, "usd_per_pair": usd / solved if solved and len(unique) == len(paid) else None,
        }
    return summaries


def _costs(receipts, config):
    costs = {}
    for slot_id, outcome in receipts.items():
        r = outcome["receipt"]
        usd = price(config, r["input_tokens"], r["output_tokens"], r["cached_tokens"])
        costs[slot_id] = {k: v for k, v in r.items() if k != "output_text"} | {
            "usd": float(usd), "elapsed_ns": outcome["elapsed_ns"],
        }
    return costs


def _control_scores(controls, panel):
    results = []
    for row in controls:
        public, private = panel[row["project"]]
        for mode, proposal in row["proposals"].items():
            verdict = _observe(public, private, row["mirror"], proposal)
            results.append({k: v for k, v in row.items() if k != "proposals"}
                           | {"branch": mode, "proposal": proposal} | verdict)
    summaries = {}
    for mode in ("FIRST", *MODES, *LOCAL):
        group = [r for r in results if r["branch"] == mode]
        by_project = Counter(r["project"] for r in group if r["solved"])
        summaries[mode] = {
            "solved": sum(v == 2 for v in by_project.values()), "eligible": len(panel),
            "correct_worlds": sum(by_project.values()), "worlds": len(group),
            "refusals": sum(r["proposal"] is None for r in group),
        }
    return {"branches": summaries, "rows": results}


def _observe(public, private, mirror, proposal):
    probes = public["task"]["probes"]
    allowed = any(p["id"] == proposal and p["cost"] <= 1 for p in probes)
    verdict = judge_ii(public, private, mirror, proposal)
    require(verdict["valid"] == allowed and (allowed or verdict["observation"] is None),
            "executor and judge disagree")
    return verdict | {"probe_allowed": allowed, "executed": proposal if allowed else None}


def score(work, worlds, plan_sha256=None):
    plan, controls, judges = verify(work, worlds, plan_sha256)
    status, receipts = _resume(work, plan)
    panel = {p["project"]: (p, private) for p, private in worlds}
    costs = _costs(receipts, plan["config"])
    response_counts = Counter(c["response_id"] for c in costs.values())
    rows = []
    grouped = {p: {k: [] for k in MODES} for p in panel}
    for assignment in plan["assignments"]:
        public, private = panel[assignment["project"]]
        receipt = receipts.get(assignment["slot_id"], {}).get("receipt")
        label, proposal = _proposal(receipt)
        if receipt and (response_counts[receipt["response_id"]] != 1
                        or receipt["model"] != plan["config"]["model"]
                        or receipt["effort"] not in (plan["config"]["effort"], "unknown")):
            label, proposal = "excluded", None
        verdict = _observe(public, private, assignment["mirror"], proposal)
        if label == "submitted":
            label = "invalid" if not verdict["valid"] else "correct" if verdict["solved"] else "error"
        row = assignment | {
            "response_id": receipt["response_id"] if receipt else None,
            "proposal": proposal, "outcome": label,
            "technical_missing": label in ("missing", "incomplete", "excluded"),
        } | verdict
        rows.append(row)
        grouped[row["project"]][row["branch"]].append(row)
    projects = []
    for project, (public, _) in panel.items():
        projects.append({
            "project": project, "group": public["group"], "domain": public["task"]["domain"],
            "branches": {k: _combine(pair) for k, pair in grouped[project].items()},
        })
    groups = {}
    for group in ("A", "B"):
        subset = [p for p in projects if p["group"] == group]
        if subset:
            groups[group] = {
                "primary": _paired(subset, "TXT"), "one": _paired(subset, "ONE"),
                "branches": _branches([r for r in rows if r["group"] == group], subset, costs),
            }
    missing = sum(row["technical_missing"] for row in rows)
    return {
        "status": status, "model_series_complete": (
            status["transport"] == "api" and status["state"] == "COMPLETE" and missing == 0),
        "coverage": {"assignments": len(rows), "evaluated": len(rows) - missing,
                     "technical_missing": missing},
        "sensitivity": sensitivity(len(projects)), "bootstrap": {"seed": SEED, "draws": DRAWS},
        "primary": _paired(projects, "TXT"), "groups": groups,
        "branches": _branches(rows, projects, costs), "rows": rows, "projects": projects,
        "controls": _control_scores(controls, panel), "costs": costs, "judges": judges,
    }
