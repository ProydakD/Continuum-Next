"""Только разрешённая проекция: физические dispatch, уникальные ID ответов и цена."""

from collections import Counter, defaultdict
from decimal import Decimal
from hashlib import sha256

from .io import canon, digest, keyed, keys, read, require, rows, same

MODELS = {"primary": "gpt-6.3-astra", "replication": "gpt-6.2-sol"}
IDENTITY = ("study", "project", "world", "branch", "role", "repeat", "step")


def assignment(series, row):
    return digest([series, {k: row[k] for k in IDENTITY}, MODELS[row["role"]]])


def rate(call, rates):
    u = call["usage"]
    details = u["input_tokens_details"]
    writes = details["cache_write_tokens_details"]
    a = writes["ttl_30m_tokens"]
    b = writes["ttl_12h_tokens"]
    same(a + b, details["cache_write_tokens"], "cache writes")
    read_tokens = details["cached_tokens"]
    nt = u["input_tokens"] - a - b - read_tokens
    out = u["output_tokens"]
    reasoning = u["output_tokens_details"]["reasoning_tokens"]
    require(min(a, b, read_tokens, nt, out - reasoning, reasoning) >= 0, "usage")
    same(u["total_tokens"], u["input_tokens"] + out, "tokens")
    fees = {k: Decimal(x) for k, x in rates["models"][call["model"]].items()}
    live = nt * fees["input"] + a * fees["write_30m"] + b * fees["write_12h"] + read_tokens * fees["cached"]
    completion = out * fees["output"]
    if u["input_tokens"] > rates["ordinary_context_through"]:
        live *= Decimal(rates["long_input_multiplier"])
        completion *= Decimal(rates["long_output_multiplier"])
    return Counter(input=u["input_tokens"], cached=read_tokens, write_30m=a, write_12h=b,
                   output=out, reasoning=reasoning, responses=1, usd=(live + completion) / 1000000)


def reconcile(roster, calls, rates, anchors=None):
    """anchors — отображение dispatch → SHA, не позиция записи в выгрузке."""
    plans = keyed(roster, "dispatch_id")
    answers = keyed(calls, "dispatch_id")
    for field in ("response_sha256", "receipt_sha256", "assignment_id"):
        keyed(answers.values(), field)
    expected = {key for key, p in plans.items() if p["state"] == "terminal"}
    keys(answers, expected, "terminal")
    if anchors is not None:
        keys(anchors, expected, "frozen receipt IDs")
    totals = defaultdict(Counter)
    rates_id = digest(rates)
    for dispatch, plan in plans.items():
        serial = assignment(plan["series"], plan)
        same(plan["requested_model"], MODELS[plan["role"]], dispatch, "version")
        same(plan["assignment_id"], serial, dispatch, "assignment")
        same(dispatch, f"{serial}:step-{plan['step']}:try-{plan['attempt']}", "dispatch")
        if plan["state"] == "prepared":
            same((plan["sent"], plan["finished"]), (None, None), dispatch, "not sent")
            continue
        require(plan["state"] == "terminal" and plan["prepared"] <= plan["sent"] <= plan["finished"],
                dispatch, "timing")
        call = answers[dispatch]
        for k in ("body_sha256", "assignment_id", "group", "role", "branch"):
            same(plan[k], call[k], dispatch, k)
        same(call["model"], plan["requested_model"], dispatch, "returned version")
        same((call["effort"], call["service_tier"], call["transport"], call["status"],
              call["format_valid"], call["http"]), ("xhigh", rates["tier"], "received", "completed", True, 200),
             dispatch, "response")
        if anchors is not None:
            same(digest(call), anchors[dispatch], dispatch, "stale or changed receipt")
        quote = call["quote"]
        same(quote["date"], plan["sent"][:10], dispatch, "date")
        same(quote["rate_sha256"], rates_id, dispatch, "price sheet")
        used = rate(call, rates)
        for label in ("usd", "min_usd", "max_usd"):
            same(Decimal(quote[label]), used["usd"], dispatch, label)
        for label in (call["group"], "ALL"):
            totals[call["model"] + "/" + label].update(used)
    for item in totals.values():
        item["usd"] = format(item["usd"], "f")
    return plans, answers, totals


def load(data, experiments):
    root = data / "runs/api"
    rates = read(experiments / "transport/standard-2026-12-25.json")
    return reconcile(rows(root / "roster.jsonl.gz"), rows(root / "calls.jsonl.gz"), rates)


def negative_controls(plans, answers, rates):
    """Контроль на отдельных копиях реальных открытых проекций."""
    subset = sorted(k for k in answers if answers[k]["group"] == "tune")[:8]
    anchors = {k: digest(answers[k]) for k in subset}
    roster = [plans[k].copy() for k in subset]
    calls = [answers[k].copy() for k in subset]
    expected = reconcile(roster, calls, rates, anchors)[2]
    attempts = {
        "lost": calls[:-1],
        "duplicate": calls + [calls[0].copy()],
        "id": [dict(calls[0], assignment_id="0" * 64)] + calls[1:],
        "version": [dict(calls[0], model="other")] + calls[1:],
        "stale": [dict(calls[0], receipt_sha256=answers[next(k for k in answers if k not in subset)]["receipt_sha256"])]
                 + calls[1:],
    }
    outcomes = {}
    for kind, modified in attempts.items():
        try:
            reconcile(roster, modified, rates, anchors)
        except ValueError as exc:
            outcomes[kind] = str(exc)
        else:
            raise ValueError(f"{kind}: failed to detect corruption")
    same(reconcile(roster[1:] + roster[:1], calls[::-1], rates, anchors)[2], expected, "permutation")
    outcomes["permutation"] = "unchanged"
    return outcomes


def trial_label(row):
    return digest([row[k] for k in ("project", "world", "branch", "role", "repeat")])


def unsent(data, plans):
    path = data / "assignments"
    metadata = read(path / "III/columns.json")
    lock = read(path / "locks/III-assignments.json")
    same(lock["sent"], 0, "III final")
    same(metadata["models"], MODELS, "III versions")
    for block, record in metadata["blocks"].items():
        sealed = lock["assignments"][block]
        for field, attr in [("projection", "projection"), ("devices", "meter"),
                            ("assignments", "assignment"), ("certificates", "certificate")]:
            same(record[field], sealed[attr], block, field)
        same(record["source"], sealed["source"]["source"], block, "source")
    digest_all = sha256()
    by_block = Counter()
    seen = set()
    for block, p, case, m0, m1 in rows(path / "III/projects.jsonl.xz"):
        require(p not in seen, p, "duplicate III project")
        seen.add(p)
        for world, order in (("m0", m0), ("m1", m1)):
            same(sorted(order), list(range(18)), p, world)
            for i in order:
                role, branch = metadata["columns"][i]
                ident = dict(study="III", project=p, world=world, branch=branch, role=role, repeat=0, step=0)
                serial = assignment(metadata["series"], ident)
                expanded = dict(ident, case=case, block=block, model=MODELS[role], assignment_id=serial)
                digest_all.update(canon(expanded) + b"\n")
                by_block[block] += 1
    same(digest_all.hexdigest(), metadata["expanded_sha256"], "expanded III")
    same(sum(by_block.values()), lock["prepared"], "III total")
    keys(by_block, lock["assignments"], "III blocks")
    same(set(by_block.values()), {5976}, "III volume")
    final = read(path / "VI/roster.json")
    series = read(path / "VI/dispatch.json")["series"]
    families = Counter()
    pending = set()
    for label, task in final.items():
        same(trial_label(task), label, "VI final")
        pending.add(assignment(series, task))
        families[task["project"]] += 1
    same(len(pending), len(final), "VI duplicate first step")
    same(sorted(families.values()), [10] * 6, "VI families")
    for plan in plans.values():
        require(plan["series"] not in (series, metadata["series"]), "unexpected final dispatch")
    return {"III": dict(blocks=len(by_block), assigned=sum(by_block.values()), sent=0, sha256=digest_all.hexdigest()),
            "VI": dict(families=len(families), assigned=len(final), sent=0, sha256=digest(sorted(pending)))}
