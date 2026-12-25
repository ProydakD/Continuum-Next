"""Пересчёт VI без дерева JS, скрытых примеров, ключей и повторных запросов."""
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal
from itertools import product
from statistics import mean, median

from ..transport.protocol import MODELS, assignment_id, matches_model
from ..transport.queue import Queue
from .experiment import ARMS, frozen, groups, key, read, save, sha
from .history import digest, wire


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def ms(start, end):
    return round((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() * 1000, 3)


def receipt(row):
    result = row["result"]
    plain = {k: v for k, v in row.items() if k != "result"}
    public = {k: result.get(k) for k in (
        "model", "effort", "profile_match", "transport", "http", "service_tier", "format_valid",
        "status", "reason", "price", "usage")}
    response = result.get("response_id")
    return dict(plain, result=public, receipt=digest(result), response=digest(response) if response else None)


def first_probe(task, record):
    """Заранее заданный прокси: открыт изменяемый модуль или воспроизведено падение до правки."""
    action, output = record["action"], record["output"]
    useful = (action == "read" and output["path"] in task["editable"]) or (
        action == "test" and not output["ok"] and "example=fail" in output["stdout"])
    return dict(action=action, useful=useful, output_sha256=digest(output))


def write_rows(path, rows):
    with path.open("xb") as out:
        for row in rows:
            out.write(wire(row) + b"\n")


def export(out, tables):
    seal, roster = frozen(out)
    traces = read(out / "traces.json")
    pins = read(out / "submissions.json")
    require(roster.keys() == pins.keys() == traces.keys(), "missing seal")
    observed, calls = [], []
    with Queue(out / "queue.sqlite") as db:
        calls.extend(receipt(r) for r in db.receipts())
        for label, sequence in groups(db, seal, roster):
            slot = roster[label]
            task = read(out / "tasks" / (slot["world"] + ".json"))
            require(digest(task) == slot["task_digest"], "task drift")
            trace = traces[label]
            first = read(out / "first" / (label + ".json"))
            grade = read(out / "grades" / (label + ".json"))
            require(pins[label] == digest(first) and first["dispatch"] == sequence[-1]["dispatch_id"]
                    == grade["dispatch"] and first["patch_sha256"] == grade["patch_sha256"], "grade drift")
            actions, tool_ns, before = [], 0, digest({})
            for i, row in enumerate(sequence):
                step = read(out / "steps" / label / f"{i}.json")
                require(step["before"] == before and step["patch_sha256"] == digest(step["patch"])
                        and step["dispatch"] == row["dispatch_id"] and step["receipt_hash"] == digest(row["result"]),
                        "invalid step chain")
                if not i:
                    probe = first_probe(task, step)
                before = step["patch_sha256"]
                actions.append(dict(dispatch=row["dispatch_id"], action=step["action"], receipt=step["receipt_hash"],
                                    output=digest(step["output"]), patch=before, record=digest(step)))
                tool_ns += step["elapsed_ns"]
            require(first["record_sha256"] == digest(step) and first["action"] == step["action"]
                    and before == first["patch_sha256"], "not the first submission")
            observed.append(dict(label=label, first=first, actions=actions, probe=probe,
                                 proof=digest(grade), accepted=grade["ok"], reason=grade["reason"],
                                 visible=grade.get("visible"), hidden=grade.get("hidden"),
                                 control=trace.get("mandatory_refusal", False), records=trace["records"],
                                 history_bytes=trace["bytes"], history_sha256=trace["visible_sha256"],
                                 preparation_ns=trace["elapsed_ns"], update_ns=trace.get("setup_ns", 0),
                                 tool_ns=tool_ns, grading_ns=grade["grading_ns"]))
    tables.mkdir(parents=True, exist_ok=False)
    save(tables / "freeze.json", seal)
    save(tables / "roster.json", roster)
    save(tables / "pins.json", pins)
    write_rows(tables / "calls.jsonl", calls)
    write_rows(tables / "trials.jsonl", observed)
    data = recount(tables)
    for role, rows in data.pop("stats").items():
        write_rows(tables / f"{role}.jsonl", rows)
    save(tables / "summary.json", data)
    save(tables / "families.json", sorted({r["project"] for r in roster.values()}))
    save(tables / "manifest.json", {p.name: sha(p) for p in tables.iterdir()})
    return replay(tables)


def replay(tables):
    files = read(tables / "manifest.json")
    require(files == {p.name: sha(p) for p in tables.iterdir() if p.name != "manifest.json"}, "file drift")
    data = recount(tables)
    for role, rows in data.pop("stats").items():
        require(rows == rows_of(tables, role), "stats drift")
    require(data == read(tables / "summary.json"), "summary drift")
    return {role: rec["arms"] for role, rec in data.items()}


def rows_of(tables, name):
    import json
    with (tables / (name + ".jsonl")).open("rb") as stream:
        return [json.loads(row) for row in stream]


def validate_calls(roster, calls, series):
    by_trial = defaultdict(list)
    identities, responses = set(), set()
    for row in calls:
        label = key(row)
        require(label in roster and row["state"] == "terminal" and row["sent"]
                and row["study"] == "VI" and row["phase"] == "work", "unassigned request")
        aid = assignment_id(series, dict(row, body={"model": row["requested_model"]}))
        require(row["assignment_id"] == aid and row["dispatch_id"] not in identities
                and row["dispatch_id"] == f"{aid}:step-{row['step']}:try-{row['attempt']}"
                and row["requested_model"] == MODELS[row["role"]]
                and row["wire_sha256"] == row["body_sha256"], "dispatch mismatch")
        if not row["step"]:
            require(row["body_sha256"] == roster[label]["body_hash"], "initial body drift")
        identities.add(row["dispatch_id"])
        if row["response"]:
            require(row["response"] not in responses, "duplicate confirmation")
            responses.add(row["response"])
        by_trial[label].append(row)
    require(by_trial.keys() == roster.keys(), "call roster mismatch")
    return by_trial


def one_trial(slot, row, calls, pin):
    current = None
    attempts = sorted(calls, key=lambda x: (x["step"], x["attempt"]))
    used = {}
    api_ms, known, missing, tokens = 0, Decimal(0), 0, Counter()
    for call in attempts:
        step = call["step"]
        earlier = used.get(step)
        require((earlier is None and call["attempt"] == 1) or (
            earlier and earlier["result"]["transport"] == "rejected" and earlier["attempt"] + 1 == call["attempt"]
            and earlier["body_sha256"] == call["body_sha256"]), "unexpected resubmission")
        used[step] = call
        api_ms += ms(call["sent"], call["finished"])
        r = call["result"]
        quote = r["price"]["usd"]
        if quote is not None:
            known += Decimal(quote)
        else:
            missing += 1
        usage = r["usage"] or {}
        for name in ("input_tokens", "output_tokens"):
            if name in usage:
                tokens[name] += usage[name]
    require(len(used) == len(row["actions"]), "wrong step count")
    for i, action in enumerate(row["actions"]):
        call = used[i]
        require(current == call["parent"] and action["dispatch"] == call["dispatch_id"]
                and action["receipt"] == call["receipt"], "stale call")
        current = call["dispatch_id"]
        if action["action"] not in {"transport", "incomplete_or_profile", "format"}:
            result = call["result"]
            require(result["format_valid"] and result["profile_match"] and result["status"] == "completed"
                    and matches_model(MODELS[slot["role"]], result["model"]), "unconfirmed call")
    first = row["first"]
    require(digest(first) == pin and first["dispatch"] == current and first["record_sha256"] == action["record"]
            and first["action"] == action["action"] and action["patch"] == first["patch_sha256"]
            and first["label"] == row["label"] and first["step"] == len(used) - 1, "invalid submission seal")
    require(row["probe"]["action"] == row["actions"][0]["action"]
            and row["probe"]["output_sha256"] == row["actions"][0]["output"], "first probe drift")
    accepted = bool(not row["control"] and row["visible"] and row["hidden"] and first["action"] == "submit"
                    and first["patch_sha256"] != digest({}) and row["reason"] == "ok")
    require(row["accepted"] is accepted, "acceptance without evidence")
    complete = (first["action"] in ("submit", "abstain")
                and row["reason"] not in {"infrastructure", "integrity"})
    elapsed = api_ms + (row["preparation_ns"] + row["tool_ns"] + row["grading_ns"]) / 1e6
    return dict(slot, accepted=int(accepted), complete=complete, control=row["control"], reason=row["reason"],
                submit=first["action"] == "submit", refusal=first["action"] == "abstain",
                useful=row["probe"]["useful"], denied=sum(a["action"] == "denied" for a in row["actions"]),
                records=row["records"], history_bytes=row["history_bytes"], memory_ns=row["preparation_ns"],
                setup_ns=row["update_ns"], tool_ns=row["tool_ns"], grade_ns=row["grading_ns"],
                elapsed_ms=elapsed, wall_ms=ms(attempts[0]["sent"], attempts[-1]["finished"]),
                calls=len(attempts), api_ms=api_ms, known=known, charge_unknown=missing, tokens=tokens)


def describe(items):
    n = len(items)
    def total(k):
        return sum(r[k] for r in items)
    passed = total("accepted")
    correct = [r["elapsed_ms"] for r in items if r["accepted"]]
    amount = total("known")
    tokens = sum((r["tokens"] for r in items), Counter())
    return dict(n=n, passed=passed, submitted=total("submit"), completed=total("complete"),
                among_completed=passed / total("complete") if total("complete") else None,
                among_submitted=passed / total("submit") if total("submit") else None,
                refused=total("refusal"), useful=total("useful"), denied=total("denied"),
                reasons=dict(Counter(r["reason"] for r in items)), calls=total("calls"), tokens=dict(tokens),
                known_usd=str(amount), charge_unknown=total("charge_unknown"),
                per_task_usd=str(amount / n) if not total("charge_unknown") else None,
                per_success_usd=str(amount / passed) if passed and not total("charge_unknown") else None,
                median_active_ms_to_pass=median(correct) if correct else None,
                totals={k: total(k) for k in ("records", "history_bytes", "setup_ns", "memory_ns",
                                               "tool_ns", "grade_ns", "api_ms", "wall_ms")})


def pair_matrix(panels, a, b):
    counts = Counter()
    for panel in panels.values():
        counts[str(panel[a]["accepted"]) + str(panel[b]["accepted"])] += 1
    return {key: counts[key] for key in ("11", "10", "01", "00")}


def family_rows(panels, model):
    families = defaultdict(list)
    for (family, case), panel in sorted(panels.items()):
        families[family].append(panel)
    for family, tasks in sorted(families.items()):
        rec = dict(metric="VI", model=model, candidate="FULL", baseline="SQL", project=family, n=len(tasks))
        for letter, name in (("a", "FULL"), ("b", "SQL")):
            group = [panel[name] for panel in tasks]
            success = sum(r["accepted"] for r in group)
            missing = Counter(r["reason"] for r in group if not r["complete"])
            rec[letter] = success / len(group)
            rec[letter + "_sum"] = success
            if missing:
                rec.update({letter + "_done": len(group) - missing.total(), letter + "_missing": dict(missing),
                            letter + "_lo": rec[letter], letter + "_hi": (success + missing.total()) / len(group)})
        yield rec


def recount(tables):
    seal, roster, pins = (read(tables / f"{name}.json") for name in ("freeze", "roster", "pins"))
    require(digest(roster) == seal["roster_sha256"] and roster.keys() == pins.keys(), "missing assignment")
    calls = validate_calls(roster, rows_of(tables, "calls"), seal["series"])
    trials = {}
    for trial in rows_of(tables, "trials"):
        label = trial["label"]
        require(label in roster and label not in trials and key(roster[label]) == label, "unexpected trial")
        trials[label] = one_trial(roster[label], trial, calls[label], pins[label])
    require(roster.keys() == trials.keys() and len({r["control"] for r in trials.values()}) == 1,
            "incomplete roster or mixed controls")
    control = next(iter(trials.values()))["control"]
    cases = {(r["project"], r["world"]) for r in trials.values()}
    output = {"stats": {}}
    for role, model in MODELS.items():
        panels = defaultdict(dict)
        for t in trials.values():
            if t["role"] == role:
                group = panels[t["project"], t["world"]]
                require(t["branch"] not in group and t["repeat"] == 0, "replica drift")
                group[t["branch"]] = t
        require(set(panels) == cases and all(set(panel) == set(ARMS) for panel in panels.values()), "incomplete panel")
        metrics = list(family_rows(panels, model)) if not control else []
        output["stats"][role] = metrics
        output[role] = dict(model=model, control=control, series=seal["series"], families=len({f for f, _ in cases}),
                            arms={a: describe([panels[k][a] for k in sorted(panels)]) for a in ARMS},
                            paired={a + "-" + b: pair_matrix(panels, a, b) for a, b in product(ARMS, repeat=2)},
                            effect=mean(r["a"] - r["b"] for r in metrics) if metrics else None)
    return output
