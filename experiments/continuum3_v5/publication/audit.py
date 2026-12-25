"""Пересчёт публичных таблиц по назначениям. Закрытые HTTP-ответы сюда не входят."""
from collections import Counter, defaultdict
from decimal import Decimal
from hashlib import file_digest
from math import isclose
from pathlib import Path
import gzip
import json

from .roster import digest


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def verify_files(root, files):
    for name, fingerprint in files.items():
        path = (root / name).resolve()
        require(path.is_relative_to(root.resolve()) and path.is_file()
                and sha(path) == fingerprint, f"fingerprint mismatch: {name}")


def verify_data(data):
    sums = {}
    for entry in (data / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        fingerprint, name = entry.split("  ", 1)
        require(name not in sums, f"duplicate checksum: {name}")
        sums[name] = fingerprint
    actual = {p.relative_to(data).as_posix() for p in data.rglob("*")
              if p.is_file() and "__pycache__" not in p.parts}
    require(actual == set(sums) | {"SHA256SUMS"}, "missing or extra files")
    verify_files(data, sums)
    return len(sums)


def preregistration(data):
    code = Path(__file__).resolve().parents[1]
    sealed = read(data / "prereg.json")
    extra = read(data / "clarifications.json")
    require(extra["base"] == sha(data / "prereg.json")
            and sealed["snapshot"] == sha(data / "snapshot.json"), "registration chain")
    verify_files(code, sealed["code"])
    verify_files(code / "measurement", extra["measurement"])
    verify_files(data / "checks/power", sealed["power"])
    verify_files(code, read(data / "code.json"))
    require(sealed["coverage"] == sha(data / "checks/power/coverage-venv.json"),
            "invalid coverage run")
    selectors = {"I": "freeze.json", "II": "freeze.json", "III": "selection.json",
                 "IV": "freeze.json", "V": "manifest.json", "VI": "index.json"}
    for study, cfg in sealed["studies"].items():
        pilot = data / "checks" / study
        require(cfg["selector"] == sha(pilot / selectors[study]), f"selector {study}")
        label = "primary" if study in ("III", "VI") else "stats"
        require(cfg["check_rows"] == sha(pilot / (label + ".jsonl")), f"pilot {study}")
        lock = read(data / "assignments/locks" / (study + "-assignments.json"))
        require(lock["prereg"] == extra["base"], f"allocation {study}")
    return sealed


def stream(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as f:
        for line in f:
            yield json.loads(line)


def unique(records, key):
    output = {}
    for row in records:
        require(row[key] not in output, f"duplicate {key}")
        output[row[key]] = row
    return output


def completions(roster, calls, prices, models):
    from ..transport.accounting import price
    from ..transport.protocol import assignment_id

    unique(calls.values(), "response_sha256")
    totals, counts, states, costs = Counter(), Counter(), defaultdict(Counter), defaultdict(Counter)
    require(calls.keys() <= roster.keys(), "unassigned HTTP receipt")
    for key, entry in roster.items():
        role, group = entry["role"], entry["group"]
        requested = models[role]
        identity = assignment_id(entry["series"], dict(entry, body={"model": requested}))
        expected = f"{identity}:step-{entry['step']}:try-{entry['attempt']}"
        require(entry["requested_model"] == requested and identity == entry["assignment_id"]
                and key == expected, "dispatch identity changed")
        states[group][role + "/" + entry["state"]] += 1
        if key not in calls:
            require(entry["state"] == "prepared" and entry["sent"] is None
                    and entry["wire_sha256"] is None, "lost HTTP receipt")
            continue
        row = calls[key]
        require(entry["state"] == "terminal" and entry["sent"] and entry["finished"]
                and entry["wire_sha256"] == entry["body_sha256"], "incomplete dispatch")
        require(all(entry[field] == row[field] for field in (
            "assignment_id", "role", "branch", "body_sha256", "group")), "crossed receipts")
        require(row["model"] == requested and row["effort"] == "xhigh" and row["http"] == 200
                and row["transport"] == "received" and row["status"] == "completed"
                and row["format_valid"], "unconfirmed response profile")
        result = price(row, requested, entry["sent"][:10], rates=prices)
        require(result["usd"] is not None and result == row["quote"], "usage or price mismatch")
        value = Decimal(result["usd"])
        counts[requested] += 1
        totals[requested] += value
        costs[group][role] += value
    return totals, counts, states, costs


def model_links(data, calls):
    from ..development.analysis import replay

    observed = unique(stream(data / "checks/III/observations.jsonl.gz"), "dispatch_id")
    for key, row in observed.items():
        if not row["completed"]:
            require(key not in calls and row["missing"] == "prepared", "missing status changed")
            continue
        call = calls[key]
        require(all(call[k] == row[k] for k in (
            "choice", "body_sha256", "role", "branch", "assignment_id", "model", "response_sha256"
        )), "III choice detached from response")
    for split in ("dev", "check", "refusal"):
        directory = data / "checks/VI" / split
        replay(directory)
        for row in stream(directory / "calls.jsonl"):
            call = calls[row["dispatch_id"]]
            require(call["receipt_sha256"] == row["receipt"]
                    and call["response_sha256"] == row["response"]
                    and call["usage"] == row["result"]["usage"], "VI call detached from receipt")
    actual = {c["assignment_id"]: c for c in calls.values() if c["group"].startswith("journey-")}
    seen = set()
    for trial in read(data / "journey/model/score.json"):
        for session in trial["sessions"]:
            key = session["assignment_id"]
            call = actual[key]
            require(key not in seen and session["body_sha256"] == call["body_sha256"]
                    and trial["role"] == call["role"] and trial["branch"] == call["branch"]
                    and call["group"] == "journey-" + session["phase"], "journey receipt mismatch")
            seen.add(key)
    require(seen == actual.keys(), "missing journey session")


def accounting(data, sealed):
    directory = data / "runs/api"
    summary = read(directory / "accounting.json")
    prices = read(Path(__file__).resolve().parents[1] / "transport/standard-2026-12-25.json")
    require(digest(prices) == summary["prices"], "changed rates")
    models = {k: sealed["api"][k] for k in ("primary", "replication")}
    roster = unique(stream(directory / "roster.jsonl.gz"), "dispatch_id")
    calls = unique(stream(directory / "calls.jsonl.gz"), "dispatch_id")
    totals, counts, states, costs = completions(roster, calls, prices, models)
    require(len(roster) == summary["registered_dispatches"] and len(calls) == summary["unique_receipts"]
            and counts == summary["received"] and states.keys() == summary["groups"].keys(), "call counts")
    for group, record in summary["groups"].items():
        require(states[group] == record["states"] and costs[group] ==
                {k: Decimal(v) for k, v in record["usd"].items()}, f"cost group {group}")
    require(totals == {k: Decimal(v) for k, v in summary["usd"].items()}
            and sum(totals.values()) == Decimal(summary["total_usd"]), "total charge")
    model_links(data, calls)
    return dict(calls=len(calls), by_model={m: str(c) for m, c in totals.items()},
                usd=str(sum(totals.values())))


def same(left, right):
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(same(v, right[k]) for k, v in left.items())
    if isinstance(left, list):
        return len(left) == len(right) and all(same(x, y) for x, y in zip(left, right))
    if isinstance(left, float):
        return isclose(left, right, rel_tol=1e-12, abs_tol=1e-12)
    return left == right


def panels(data, sealed):
    from ..stats import read_panel, analyze

    result = {}
    for study in ("I", "II", "IV", "V"):
        cfg = sealed["studies"][study]
        design = read(data / "checks/power" / cfg["plan"])
        directory = data / ("runs" if study == "V" else "tables") / study
        roster = read(data / "assignments" / study / "roster.json")
        panel = read_panel(directory / "stats.jsonl", expected=cfg["n"], roster=roster)
        require(cfg["n"] == design["planned_n"] and cfg["check_rows"] != panel.source_sha256
                and all(v == design[k] for k, v in panel.identity.items()), f"design mismatch: {study}")
        calculated = analyze(panel)
        require(same(calculated, read(data / "tables/analysis" / (study + ".json"))),
                f"mismatched estimate: {study}")
        result.update({k: (v["effect"], v["interval"], v["decision"])
                       for k, v in calculated["metrics"].items()})
    current = data / "checks/III"
    for role in ("primary", "replication"):
        paths = {f"III-check-{p.stem}": (p, current / "blocks.json")
                 for p in current.glob(role + "*.jsonl")}
        for split in ("dev", "check"):
            top = data / "checks/VI" / split
            paths[f"VI-{split}-{role}"] = top / (role + ".jsonl"), top / "families.json"
        for label, (path, roster) in sorted(paths.items()):
            families = read(roster)
            panel = read_panel(path, expected=len(families), roster=families, descriptive=True)
            require(same(analyze(panel), read(data / "tables/analysis" / (label + ".json"))),
                    f"mismatched open estimate: {label}")
    return result
