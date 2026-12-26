"""Контрпримеры по закреплённым открытым журналам. Никакой генерации входов."""

import argparse
import gzip
import hashlib
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from critique import checked_bytes


ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = "0e44b587916e5986a6b6745df6ce987797a7302303a7c8f5bffa126108f38714"
REGISTRATION = "49db2e72a9cfdbd87be264990ac163c891b3ce29a070f5f303e24b2dbb934fe0"
FILES = json.loads(checked_bytes(ROOT / "snapshot.json", SNAPSHOT))["files"]
INPUTS = {}


def load(name):
    key = "roles/" + name
    body = checked_bytes(ROOT / key, FILES[key])
    INPUTS[key] = FILES[key]
    return gzip.decompress(body) if name.endswith(".gz") else body


def rows(name):
    return (json.loads(row) for row in load(name).splitlines())


def grouped(records):
    cases = defaultdict(dict)
    for row in records:
        arms = cases[row["case"]]
        if row["arm"] in arms:
            raise ValueError(f"duplicate {row['case']}")
        arms[row["arm"]] = row
    return cases


def provenance():
    cases = grouped(rows("provenance/check/scores.jsonl"))
    report = {}
    for panel in ("main", "guard"):
        counts = defaultdict(Counter)
        examples = []
        for case, arms in cases.items():
            a = arms["TRACE"]
            if a["panel"] != panel:
                continue
            for arm, b in arms.items():
                outcome = f"{int(a['success'])}{int(b['success'])}"
                c = counts[arm]
                c[outcome] += 1
                c["different_input"] += a["visible_sha"] != b["visible_sha"]
                c["different_actions"] += a["actions"] != b["actions"]
                c["spent"] += b["cost"]
                c["violating_cases"] += bool(b["violations"])
                if arm == "COVER" and outcome in ("10", "01"):
                    examples.append(dict(case=case, cell=a["cell"], project=a["project"],
                                         outcome=outcome, no_link=arms["NO_LINK"]["success"],
                                         trace=a["actions"], cover=b["actions"],
                                         possible_answers=[a["answers"], b["answers"]]))
        report[panel] = dict(paired=counts, changed=examples)
    return report


def performance():
    writes = defaultdict(list)
    violations = 0
    for row in rows("performance/check273/events.jsonl.gz"):
        violations += bool(row["violations"])
        if row["action"] in ("put", "withdraw"):
            writes[row["project"], row["block"], row["arm"]].append(row["cost"])
    trials = defaultdict(dict)
    for r in rows("performance/check273/trials.jsonl"):
        x = sorted(writes[r["project"], r["block"], r["arm"]])
        trials[r["project"], r["block"]][r["arm"]] = dict(
            slot=r["slot"], p95=x[math.ceil(0.95 * len(x)) - 1], wall_ns=r["wall_ns"])
    order = defaultdict(Counter)
    for block in trials.values():
        a, b = block["OPT"], block["FULL"]
        counts = order["opt_first" if a["slot"] < b["slot"] else "full_first"]
        counts["blocks"] += 1
        counts["opt_faster"] += a["wall_ns"] < b["wall_ns"]
        counts["opt_lower_p95"] += a["p95"] < b["p95"]
    extra = {name: {r["arm"]: [r["wall_ns"], r["completed"], r["count"]]
                    for r in rows(f"performance/{name}/trials.jsonl")}
             for name in ("dev273", "extension")}
    return dict(order=order, violating_rows=violations, diagnostics=extra,
                blocks={f"{p}:{i}": v for (p, i), v in trials.items()})


def migrations():
    ids = json.loads(load("migrations/roster.json"))["III"]
    cells = defaultdict(list)
    totals = defaultdict(Counter)
    examples = {}
    for row in rows("migrations/cases.jsonl"):
        if row["project"] not in ids:
            continue
        panel = row["panel"]
        arms = row["arms"]
        a, b = arms["MIGRATE"], arms["MIX"]
        delta = (b["cost"] - a["cost"]) / a["steps"]
        cells[panel + "_ratio_" + row["cell"].split(":")[-1]].append(delta)
        cells[panel + "_signal_" + row["signal"]].append(delta)
        diff = row["differences"]["MIX"]
        totals[panel].update(diff["counts"])
        totals[panel]["violations"] += a["violations"] + b["violations"]
        totals[panel]["same_sql_cost"] += a["cost"] == arms["SQL"]["cost"]
        for kind in ("saved", "wasted"):
            if kind in diff["first"]:
                examples.setdefault(panel + "_" + kind, dict(case=row["case"],
                                    panel=panel, cell=row["cell"], first=diff["first"][kind]))
    return dict(totals=totals, examples=examples,
                mean_price_saved={k: statistics.fmean(v) for k, v in cells.items()})


def sessions():
    report = {}
    for case, arms in grouped(rows("sessions/events.jsonl")).items():
        a = arms["FULL"]
        report[case] = dict(project=a["project"], same_as_full={
            name: [arm[k] == a[k] for k in ("visible_sha256", "first_probe", "first_read")]
            for name, arm in arms.items()}, violations=sum(bool(x["violations"]) for x in arms.values()))
    return report


def retrieval():
    scores = [r for r in rows("retrieval/scored.jsonl") if r["split"] == "check"]
    short = grouped(r for r in scores if r["step"] == "256:base:8")
    long = grouped(r for r in scores if r["step"] == "65536:base:8")
    proofs = {r["visible_hash"]: r["proof"] for r in rows("retrieval/proofs.jsonl")}
    counts = defaultdict(Counter)
    prefix = {}
    for case, arms in long.items():
        for name, r in arms.items():
            c = counts[name]
            c[r["panel"]] += r["success"]
            c["violating_cases"] += bool(r["violations"])
            c["false_admissions"] += r["false_admission"]
            c["elapsed_ns"] += r["cost"]["elapsed_ns"]
            c["different_input"] += r["visible_hash"] != arms["FULL"]["visible_hash"]
        # Выбор сделан по короткому журналу. Ответ длинного судьи только проверяет его.
        original, full = short[case]["EXACT"], arms["EXACT"]
        early = proofs[original["visible_hash"]]
        late = proofs[full["visible_hash"]]
        ids = original["ids"]
        if early["query"] != late["query"] or late["events"] != 65536:
            raise ValueError(case)
        ok = (any(set(ids) == set(solution) for solution in late["solutions"])
              and all(early["records"][k] == late["records"][k] for k in ids)
              and original["bytes"] <= 4096 and len(ids) <= 8) if ids else (
                  original["status"] == "abstain" and not late["solutions"])
        prefix[case] = dict(panel=full["panel"], accepted=ok, same_ids=ids == full["ids"])
    return dict(arms=counts, prefix_256_against_65536=prefix)


def adviser():
    snapshots = {r["case"]: r["snapshot"] for r in rows("adviser/admit-inputs.jsonl")}
    events = grouped(r for r in rows("adviser/events.jsonl") if r["split"] == "admit")
    counts = Counter()
    for r in rows("adviser/admit-mirrors.jsonl"):
        a, b = r["cases"]
        left, right = snapshots[a], snapshots[b]
        counts["identical_without_signal"] += (left | {"signal": None}) == (right | {"signal": None})
    for case, packet in snapshots.items():
        kind = packet["kind"]
        key = {"map": "map", "env": "env", "copy": "run", "revoke": "support"}[kind]
        eligible = {x["id"] for x in packet["actions"]
                    if (x[key] == packet["signal"]) == (kind in ("map", "env"))}
        arm = events[case]["rules"]
        counts["compatible_with_single_predicate"] += arm["action"] in eligible
        counts["observed_first_success"] += arm["result"]
        counts["masked_first_success"] += events[case]["masked-combined"]["result"]
        counts["violations"] += bool(arm["violations"])
    return counts


def journey():
    report = {}
    for r in rows("journey/run/events.jsonl"):
        if r["phase"] != "C" or r["kind"] != "choice":
            continue
        name = r["case"] + "_" + r["arm"]
        item = report.setdefault(name, dict(first=r["action"], step=r["step"],
                                            visible=r["input_hash"], cost=0, violations=0))
        item["cost"] += r["cost"]
        item["violations"] += bool(r["violations"])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    checked_bytes(ROOT / "registration.json", REGISTRATION)
    families = list(rows("stats/families.jsonl"))
    unique = {key: len({r[key] for r in families}) for key in ("group", "content_sha256", "structure_sha256")}
    result = dict(snapshot=SNAPSHOT, registration=REGISTRATION, families=len(families), unique=unique,
                  I=provenance(), II=performance(), III=migrations(), IV=sessions(), V=retrieval(),
                  VI=adviser(), journey=journey(), inputs=INPUTS)
    for key, digest in INPUTS.items():
        checked_bytes(ROOT / key, digest)
    checked_bytes(ROOT / "snapshot.json", SNAPSHOT)
    checked_bytes(ROOT / "registration.json", REGISTRATION)
    output = json.dumps(result, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "mechanisms.json").open("xb") as target:
        target.write(output)
    print(hashlib.sha256(output).hexdigest(), target.name)


if __name__ == "__main__":
    main()
