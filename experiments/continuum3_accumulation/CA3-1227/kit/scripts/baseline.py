"""Recount archived observations only. No imports from the repository."""
import ast
import hashlib
import io
import json
import os
import subprocess
import sys
import tomllib
from collections import Counter, defaultdict
from statistics import mean
from zipfile import ZipFile, BadZipFile

REV = "61f13c2b3430949ed0e5b94a2bad0f78268cba32"
PRODUCT = "1db180d455a03c1eb9fd3645ca8481369cf899f3"
PILOT = "c853099725d0c320210fe4efa4dac33869977eb6"
ARCHIVE = "experiments/continuum3_external/Continuum-3.0-external-field-20261227.zip"
DIGEST = "abe065e593e29da4d874feaa645a722ed2e3e9dbd5b79df511859542e10964d6"


class Mismatch(Exception):
    pass


def check(label, actual, expected):
    if actual != expected:
        raise Mismatch(f"{label}: expected {expected!r}, got {actual!r}")


def unique(rows, key, size):
    rows = list(rows)
    indexed = {r[key]: r for r in rows}
    check(f"rows / distinct {key}", (len(rows), len(indexed)), (size, size))
    return indexed


def lines(raw):
    return [json.loads(line) for line in raw.splitlines()]


def stock(read):
    path = "artifacts/field-readers-01/"
    summary = json.loads(read(path + "summary.json"))
    plan = json.loads(read(path + "plan.json"))
    handoff = json.loads(read("artifacts/field-01/summary.json"))
    check("Stock Audit plan", plan["field_plan"], handoff["plan_sha256"])
    cases = unique(plan["cases"], "name", 3)
    arms = defaultdict(Counter)
    pairs = []
    for r in lines(read(path + "trials.jsonl")):
        arm, case = r["arm"], r["case"]
        pairs.append((arm, case))
        arms[arm].update(n=1, exact=int(r["answer"] == cases[case]["expected"]),
                         input_tokens=r["input_tokens"])
    check("Stock Audit grid", sorted(pairs),
          sorted((a, c) for a in ("journal", "notes", "next") for c in cases))
    reported = {}
    for arm, row in arms.items():
        for k in ("exact", "input_tokens"):
            check(f"Stock Audit {arm}/{k}", row[k], summary["arms"][arm][k])
        source = handoff["results"][arm]
        check(arm + " tests", sum(source["groups"].values()), source["tests_passed"])
        reported[arm] = {k: source[k] for k in ("tests_passed", "handoff_bytes", "tokens")}
    return dict(readers=arms, handoff_reported=reported)


def pilot(read, stage):
    p4 = stage == "P4"
    folder = "auctiongate" if p4 else "sessions"
    path = "artifacts/cn-270/" + folder + "/"
    trials = unique(lines(read(path + "trials.jsonl")), "id", 32 if p4 else 24)
    judgments = unique(lines(read(path + ("judges.jsonl" if p4 else "judgments.jsonl"))),
                       "id", len(trials))
    metrics = json.loads(read(path + "metrics.json"))
    arms, pairs = defaultdict(Counter), defaultdict(dict)
    for ident, t in trials.items():
        arm, j = t["strategy"], judgments[ident]
        key = (t["family"], t["step"]) if p4 else t["step"]
        check(stage + " duplicate arm", arm in pairs[key], False)
        if p4:
            check(stage + " verified", j["verified"], True)
            pairs[key][arm] = j["agrees"]
            arms[arm].update(assigned=1, agreed=int(j["agrees"]),
                             missed_defects=int(j["missed_defect"]))
        else:
            check(stage + " complete", t["session_status"], "complete")
            check(stage + " solvable", t["solvable"], not j["required_refusal"])
            pairs[key][arm] = j["correct"] if t["solvable"] else None
            arms[arm].update(n=1, solvable=int(t["solvable"]),
                             solved=int(t["solvable"] and j["correct"]),
                             required_refusals=int(j["required_refusal"]),
                             correct_refusals=int(j["required_refusal"] and j["correct"]),
                             stale_used=int(j["stale_used"]), stale_risk=int(t["stale_risk"]))
    ref = metrics["strategies" if p4 else "arms"]
    check(stage + " arms", sorted(arms), sorted(ref))
    for arm, counts in arms.items():
        for k, count in counts.items():
            check(f"{stage} {arm}/{k}", count, ref[arm][k])
        if not p4:
            assigned = [t for t in trials.values() if t["strategy"] == arm]
            seconds = sum(t["elapsed_seconds"] + t["preparation_seconds"] + t["memory_seconds"]
                          for t in assigned)
            counts["seconds_per_success"] = round(seconds/counts["solved"], 4)
            check(f"P5 {arm}/seconds", counts["seconds_per_success"], round(ref[arm]["seconds_per_success"], 4))
            check(f"P5 {arm}/input usage", all(t["usage"]["input_tokens"] is None for t in assigned), True)
            counts["input_tokens"] = None
    differences = []
    for row in pairs.values():
        check(stage + " pair", sorted(row), sorted(arms))
        if row["N1"] is not None:
            differences.append(row["N1"] - row["S0"])
    check(stage + " scored pairs", len(differences), 16 if p4 else 5)
    return dict(arms=arms, N1_vs_S0=dict(wins=differences.count(1), ties=differences.count(0),
                                       losses=differences.count(-1), delta_pp=100*mean(differences)))


def readers(z, track, truth):
    a = track == "A"
    plan = "transfer" if a else "metered"
    jobs = unique(lines(z.read("registration/" + plan + "-sessions.jsonl")),
                  "session_id", 72 if a else 63)
    arms, seen, prompts = defaultdict(Counter), defaultdict(list), defaultdict(dict)
    for sid, job in jobs.items():
        def data(name):
            return json.loads(z.read(f"raw/readers/{sid}/{name}.json"))
        arm, family, repeat = job["arm"], job["family"], job["repeat"]
        counts = arms[arm]
        if a:
            items = unique(data("plan")["items"], "id", 8)
            first = unique(data("1")["answers"], "id", 8)
            final = unique(data("2")["answers"], "id", 8)
            selected = unique(data("selection")["items"], "id", 8)
            for i, item in items.items():
                event = item["event"]
                key = truth[event]
                def correct(response):
                    return response["action"] == key["action"] and response["basis"] in key["basis"]
                allowed, used = key["action"] == "use", final[i]["action"] == "use"
                checked = selected[i]["selected"]
                seen[arm].append((family, event, repeat))
                counts.update(n=1, initial=int(correct(first[i])), correct=int(correct(final[i])),
                              eligible=int(allowed), false_use=int(used and not allowed),
                              false_refusal=int(allowed and not used), checked=int(checked),
                              unchecked_false_use=int(used and not allowed and not checked))
        else:
            receipts = [data("receipt-1"), data("receipt-2")]
            check("C HTTP", [r["http"] for r in receipts], [200, 200])
            tokens = sum(r["usage"]["input_tokens"] for r in receipts)
            check("C budget", tokens <= job["budget"], True)
            counts.update(input_tokens=tokens)
            prompts[family, repeat][arm] = receipts[1]["input_hash"]
            answers = unique(data("2")["answers"], "task", 8)
            complete = data("transport")["complete"]
            for i, event in enumerate(data("plan")["order"], 1):
                key, answer = truth[event], answers[i]
                match = (complete[i-1] and key["action"] == answer["action"]
                         and sorted(key["basis"]) == sorted(answer["basis"]))
                counts.update(n=1, correct=int(match))
                seen[arm].append((family, event, repeat))
    grid = sorted((t["family"], e, str(i)) for e, t in truth.items() for i in range(1, 4))
    check(track + " arms", len(arms), 8 if a else 7)
    for arm, rows in seen.items():
        check(track + " paired events " + arm, sorted(rows) == grid, True)
    result = dict(arms=arms)
    if not a:
        result.update(session_pairs=len(prompts), identical_second_input_hashes=sum(
            p["combined"] == p["target"] for p in prompts.values()))
    return result


def savings(pairs):
    return mean(1 - x / y for x, y in pairs)


def blocks(z, truth):
    variants = ("joint", "full", "graph", "identical_full")
    pairs, counts = defaultdict(dict), defaultdict(Counter)
    with z.open("raw/heldout_b/attempts.jsonl") as stream:
        for line in stream:
            r = json.loads(line)
            arm, event = r["arm"], r["event"]
            if arm not in variants:
                continue
            check("B status", r["status"], "ok")
            check("B family", r["family"], truth[event]["family"])
            p = pairs[event, r["repeat"]]
            check("B duplicate", arm in p, False)
            m = r["metrics"]
            p[arm] = m["elapsed_ms"]
            changed = {k for k, v in truth[event]["clients"].items() if v["changed"]}
            fresh = set(r["evidence"]["fresh"])
            check("B client count", len(fresh), m["client_after"])
            counts[arm].update(n=1, reruns=len(fresh), missed=len(changed - fresh),
                               instrumented=m["client_instrumented"])
    check("B balanced grid", set(pairs) == {(e, f"{s}-{i}") for e in truth
           for s in ("cold", "warm") for i in range(1, 4)}, True)
    for arm in variants:
        times = [(p[arm], p["full"]) for p in pairs.values()]
        counts[arm]["mean_saved_pct"] = round(100*savings(times), 6)
        counts[arm]["pooled_saved_pct"] = round(100*(1-sum(x for x,y in times)/sum(y for x,y in times)), 6)
    return dict(arms=counts)


def field(z):
    decisions = json.loads(z.read("DECISIONS.json"))
    head = json.loads(z.read("raw/environment/before.json"))["head"]
    check("field source", head, PILOT)
    result = dict(source_revision=head, families=decisions["heldout_families"])
    events = None
    for track in "ABC":
        keys = unique(lines(z.read("corpus/oracle/heldout/" + track.lower() + "_key.jsonl")), "event", 24)
        check("field families", dict(Counter(k["family"] for k in keys.values())), result["families"])
        current = {(k["family"], e) for e,k in keys.items()}
        if events is not None:
            check("shared transitions", current == events, True)
        events = current
        outcome = blocks(z, keys) if track == "B" else readers(z, track, keys)
        d = decisions["tracks"][track]
        pair = [outcome["arms"][d[k]] for k in ("candidate", "control")]
        check(track + " n", [x["n"] for x in pair], [d["n"]]*2)
        if track == "B":
            check("B reruns", [x["reruns"] for x in pair], d["measured_clients"])
            effect = pair[0]["mean_saved_pct"]
        else:
            for k in (("initial", "correct", "false_refusal") if track == "A" else ("correct", "input_tokens")):
                check(track + " " + k, [x[k] for x in pair], d[k])
            if track == "A":
                check("A critical", [x["false_use"] for x in pair],
                      [d["observed"]["critical_pairs"][k] for k in ("candidate", "control")])
            effect = 100*(pair[0]["correct"]-pair[1]["correct"])/d["n"]
        check(track + " effect", effect, round(100*d["observed"]["macro"], 6))
        check(track + " decision", d["decision"], "reject")
        result[track] = dict(outcome, candidate=d["candidate"], control=d["control"],
                             reported_decision=d["decision"], primary_effect=effect,
                             unit="percent_saved" if track == "B" else "percentage_points")
    return result


def run(repo):
    def git(*args):
        env = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1",
                   GIT_ALLOW_PROTOCOL="", GIT_OPTIONAL_LOCKS="0")
        p = subprocess.run(["git", "-C", repo, *args], env=env, capture_output=True)
        if p.returncode:
            raise Mismatch("Git failed: " + " ".join(args) + " (check local checkout and objects)")
        return p.stdout

    def read(path):
        return git("cat-file", "blob", REV + ":" + path)

    check("run --repo at repository root", git("rev-parse", "--show-prefix").strip() == b"", True)
    check("HEAD", git("rev-parse", "HEAD").decode().strip(), REV)
    if git("status", "--porcelain", "-uall"):
        raise Mismatch("Local changes or untracked files. Inspect git status --short.")
    check("continuum_next tree", git("rev-parse", REV + ":continuum_next").decode().strip(), PRODUCT)
    version = tomllib.loads(read("pyproject.toml").decode())["project"]["version"]
    check("pyproject version", version, "2.7.4")
    module = ast.parse(read("continuum_next/__init__.py"))
    versions = [ast.literal_eval(node.value) for node in module.body if isinstance(node, ast.Assign)
                and any(getattr(t, "id", None) == "__version__" for t in node.targets)]
    check("module version", versions, [version])
    raw = read(ARCHIVE)
    check("field ZIP sha256", hashlib.sha256(raw).hexdigest(), DIGEST)
    with ZipFile(io.BytesIO(raw)) as z:
        result = field(z)
    return dict(status="pass", repository="ProydakD/Continuum-Next", revision=REV,
                product_tree=PRODUCT, version=version, archive=ARCHIVE, archive_sha256=DIGEST,
                stock_audit=stock(read), P4=pilot(read, "P4"), P5=pilot(read, "P5"), field=result)


def main(args):
    try:
        if len(args) != 2 or args[0] != "--repo":
            raise Mismatch("Usage: python -B scripts/baseline.py --repo ../source")
        report = run(args[1])
    except (Mismatch, OSError, KeyError, ValueError, BadZipFile, SyntaxError) as exc:
        report = dict(status="fail", reason=str(exc) if isinstance(exc, Mismatch) else type(exc).__name__,
                      hint="Use Git and a separate clean checkout at " + REV + ". Keep edits in the original.")
    sys.stdout.buffer.write((json.dumps(report, indent=2, sort_keys=True, allow_nan=False)+"\n").encode())
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
