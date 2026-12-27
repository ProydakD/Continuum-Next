"""Офлайн-повтор: никакой сети, моделирования ответов или перезаписи первичных файлов."""
import argparse
from collections import Counter
from pathlib import Path
import tempfile

from .arm_b import scoring as b
from .arm_b.trial import assignments, plan_paths, records
from .arm_c.replay import replay as machine_replay
from .files import ROOT, dump, jsonl, read, rows, sha
from .observations import paid_ledger, replay_stage
from .oracle.release import release
from .oracle.verify import verify as verify_reference
from .paired import aggregate
from .sources.provider import events

FIXED = {"A": "frequency_then_number", "B": "full", "C": "target"}
THRESHOLDS = {"A": .05, "B": .15, "C": .05}
STATUS = ("blocked", "reject", "replicate", "inconclusive")


def classify(track, matched, *, valid, critical, guards, adequate):
    values = matched["per_family"]
    useful = (len(values) >= 3 and sum(x > 0 for x in values.values()) > len(values)/2
              and min(matched["omit_family"].values()) > 0)
    if not valid:
        return "blocked"
    if critical or (adequate and matched["macro"] <= 0):
        return "reject"
    if adequate and guards and useful and matched["macro"] >= THRESHOLDS[track]:
        return "replicate"
    return "inconclusive"


def entry(track, estimate, valid, guards, incidence, extra, *, counts):
    adequate = (set(counts) == set(estimate["per_family"]) and len(counts) >= 3 and min(counts.values()) >= 8)
    verdict = classify(track, estimate, valid=valid, critical=incidence, guards=all(guards.values()),
                       adequate=adequate)
    return dict(decision=verdict, track=track, valid=valid, adequate=adequate, observed=estimate,
                control=FIXED[track], threshold=THRESHOLDS[track], critical_events=incidence,
                guards=guards, independent_events=sum(counts.values()), **extra)


def decide(out, result, summary_b):
    counts = Counter(r["family"] for r in events("heldout"))
    data = {}
    a = result["transfer"]
    control = a["control"]
    cnd, ctl = a["methods"]["contrast_targeted"], a["methods"][control]
    match = aggregate("A", ROOT/"registration/transfer-pairs.jsonl", out/"transfer"/f"observed-{control}.jsonl")
    valid = control == FIXED["A"] and 0 < cnd["eligible"] < cnd["n"]
    guards = dict(no_more_false_refusals=cnd["false_refusal"] <= ctl["false_refusal"],
                  distinct_examples=not cnd["equal_examples"] and not cnd["fallback_examples"],
                  extra_benefit=all(a["comparisons"][component]["effect"] > 0
                                    for component in ("contrast_self", "diverse_targeted")))
    extra = dict(candidate="contrast_targeted", n=cnd["n"], initial=[cnd["first_success"], ctl["first_success"]],
                 correct=[cnd["success"], ctl["success"]], eligible=cnd["eligible"],
                 false_refusal=[cnd["false_refusal"], ctl["false_refusal"]],
                 initial_critical=[cnd["first_critical"], ctl["first_critical"]])
    data["A"] = entry("A", match, valid, guards, cnd["critical"], extra, counts=counts)

    control = FIXED["B"]
    match = aggregate("B", plan_paths("heldout", control), out/"heldout_b"/f"{control}-observed.jsonl")
    joint, full = summary_b["arms"]["joint"], summary_b["arms"][control]
    valid = control in summary_b["valid"] and "full" in summary_b["valid"]
    guards = dict(vs_all=all(summary_b["effects"][name]["all"]["macro"] > 0 for name in summary_b["valid"]),
                  no_false_use=not joint["false_use"], no_misses=not joint["misses"])
    extra = dict(candidate="joint", n=match["pairs"], unique_clients=summary_b["unique_clients"],
                 unique_changes=summary_b["unique_changes"], measured_clients=[joint["reruns"], full["reruns"]],
                 excess=[joint["extra"], full["extra"]], fallback=joint["fallback"],
                 cold=summary_b["effects"][control]["cold"]["macro"],
                 warm=summary_b["effects"][control]["warm"]["macro"])
    data["B"] = entry("B", match, valid, guards, joint["critical"], extra, counts=counts)
    if data["B"]["decision"] != summary_b["verdict"]:
        raise ValueError("Inconsistent time decision")

    ctx = result["metered"]
    methods, match = ctx["methods"], ctx["primary"]
    joint, target = methods["combined"], methods[FIXED["C"]]
    valid = (joint["input_tokens"] is not None and target["input_tokens"] is not None
             and joint["sessions"] == target["sessions"] == 3*len(counts))
    costs = rows(out/"heldout_c/codecs.jsonl")
    loss = [r for r in costs if r["codec"] in ("170", "170-rows") and not r["exact"]]
    machine = read(out/"heldout_c/summary.json")
    silent = sum(table["combined"]["critical"] for table in machine.values())
    guards = dict(extra_benefit=all(joint["success"] > methods[arm]["success"] for arm in ("dialog", "codec")),
                  lossless=not loss, no_silent_truncation=not silent)
    extra = dict(candidate="combined", n=match["pairs"], correct=[joint["success"], target["success"]],
                 input_tokens=[joint["input_tokens"], target["input_tokens"]],
                 token_limit_per_session=5120, reader_incidents=joint["critical"], machine_incidents=silent,
                 lossless_mismatches=len(loss))
    data["C"] = entry("C", match, valid, guards, joint["critical"] + len(loss) + silent, extra, counts=counts)
    return dict(scope="external_pilot_only", version="2.7.4", product_permission=False,
                family_weights="equal", ordered_counts="candidate,control",
                distinct_heldout_events=sum(counts.values()), heldout_families=dict(counts),
                tracks=data, combined_experiment_required=all(r["decision"] == "replicate" for r in data.values()))


def _counterexamples(out, split):
    """Минимальные карточки A и наблюдаемые исходы B, не симуляция новых ответов."""
    stage = "transfer" if split == "heldout" else "calibration"
    log = rows(ROOT/"raw/oracle"/split/"store.jsonl")
    verifications = rows(ROOT/"raw/oracle"/split/"executions.jsonl")
    report = []
    for r in rows(out/stage/"critical.jsonl"):
        key = r["truth"]
        evidence = [dict(repeat=l["repeat"], spec=l["spec"], claim=l["result"]["claim"],
                         included=l["result"]["included"], scope=l["result"]["scope"])
                    for l in log if l["id"] == key["id"]]
        observations = {v["side"]: v["value"]["items"][key["slot"]]
                        for v in verifications if v["event"] == r["event"] and v["family"] == r["family"]
                        and v["purpose"] == "primary"}
        if len(evidence) != 2 or set(observations) != {"before", "after"}:
            raise ValueError("Missing support for critical case")
        report.append({**{k: r[k] for k in ("family", "event", "session_id", "repeat", "arm", "blind_id",
                                             "raw_ref", "card", "selection", "first", "final", "truth")},
                       "store": evidence, "execution": observations})
    jsonl(out/stage/"incidents.jsonl", report)
    examples = []
    for r in rows(out/(split+"_b")/"scores.jsonl"):
        if r["critical"] or r["fallback"] or r["request_only"]:
            examples.append({k: r[k] for k in ("family", "event", "arm", "repeat", "session_id", "critical",
                                                  "fallback", "request_only", "reasons", "missed", "false_use")})
    jsonl(out/(split+"_b")/"exceptions.jsonl", examples)


def check_controls(result, stats, out):
    if (result["calibration"]["control"] != FIXED["A"] or stats["control"] != FIXED["B"]
            or read(out/"dev_c/choice.json")["selected"] != FIXED["C"]):
        raise ValueError("Development no longer selects registered controls")


def compute(out, *, development=False):
    if Path.cwd().resolve() != ROOT:
        raise ValueError("Run from the root of the extracted laboratory")
    out.mkdir(parents=True, exist_ok=True)
    if not development:
        release(ROOT, ROOT, "verify")
    results, sessions, b_stats = {}, [], {}
    for split in (["dev"] if development else ["dev", "heldout"]):
        verify_reference(ROOT, split, events(split))
        if rows(plan_paths(split)) != assignments(split, records(split)):
            raise ValueError("Schedule B does not match external revisions")
        folder = out/(split + "_b")
        b.score_split(split, FIXED["B"] if split == "heldout" else None, folder)
        b_stats[split] = read(folder/"summary.json")
        machine_replay(split, out/(split + "_c"))
        aggregate("C", ROOT/f"registration/C-{split}-pairs.jsonl", out/(split+"_c")/"observed.jsonl")
        stages = ["donor", "calibration", "instrument"] if split == "dev" else ["transfer", "metered", "context", "known"]
        for stage in stages:
            summary, group = replay_stage(stage, out, fixed=FIXED["A"])
            results[stage] = summary
            sessions.extend(group)
        _counterexamples(out, split)
    check_controls(results, b_stats["dev"], out)
    ids = {s["session_id"] for s in sessions}
    if len(ids) != len(sessions):
        raise ValueError("Overlapping sessions")
    if development:
        return
    if {p.name for p in (ROOT/"raw/readers").iterdir()} != ids:
        raise ValueError("Unexpected reader directory")
    dump(out/"budget.json", paid_ledger(sessions))
    jsonl(out/"sessions.jsonl", sessions)
    decisions = decide(out, results, b_stats["heldout"])
    dump(out/"DECISIONS.json", decisions)
    print(" ".join(f"{key}={s['decision']} ({s['observed']['macro']:.6f})"
                   for key, s in decisions["tracks"].items()))
    return decisions


def compare(out):
    files = [p for p in out.rglob("*") if p.is_file()]
    for path in files:
        expected = ROOT / "derived" / path.relative_to(out)
        if sha(path) != sha(expected):
            raise ValueError(f"Different table: {expected.relative_to(ROOT)}")
    if (out/"DECISIONS.json").exists() and sha(out/"DECISIONS.json") != sha(ROOT/"DECISIONS.json"):
        raise ValueError("Different root decisions")
    print(f"Byte-identical tables: {len(files)}")
    return len(files)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path)
    cli.add_argument("--dev-only", action="store_true")
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    if args.out:
        if args.out.exists():
            cli.error("Choose a new output directory")
        compute(args.out, development=args.dev_only)
        if args.compare:
            compare(args.out)
    else:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            compute(path, development=args.dev_only)
            compare(path)
