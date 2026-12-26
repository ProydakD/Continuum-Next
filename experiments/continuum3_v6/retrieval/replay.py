"""Повторная свёртка первичных данных. Сохранённые времена не заменяются новыми."""

from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import ceil
from statistics import mean

from ..oracle.retrieval import judge
from .cases import DEFAULT
from .run import append, lines, write
from .selection import pack


def timing(values):
    seq = sorted(values)
    return dict(n=len(seq), total=sum(seq), p50=seq[ceil(len(seq)*.5)-1],
                p95=seq[ceil(len(seq)*.95)-1]) if seq else {"n": 0}


def identify(row):
    return row["project"], row["case"], row["step"], row["arm"]


def unique(entries, key):
    result = {}
    for entry in entries:
        name = key(entry)
        if name in result:
            raise ValueError(f"duplicate {name}")
        result[name] = entry
    return result


def score(case, proof, observation):
    result = observation["result"]
    records = result.get("records", [])
    if result["status"] == "error":
        result = dict(status="error")
    count, size = observation["limits"]
    verdict = judge(proof, result, max_records=count, max_bytes=size)
    if [r["id"] for r in records] != observation["ids"]:
        verdict["violations"].append("id_order")
    if not observation["stable"]:
        verdict["violations"].append("unstable")
    if "bytes" in observation["cost"] and observation["cost"]["bytes"] != verdict["bytes"]:
        raise ValueError("serialization discrepancy")
    if verdict["violations"]:
        verdict["success"] = False
    seen = set()
    order_errors = 0
    for row in records:
        order_errors += sum(parent not in seen for parent in row["requires"])
        seen.add(row["id"])
    fields = ("project", "case", "step", "arm", "visible_hash", "ids", "cost")
    return dict(**{k: observation[k] for k in fields}, cell=case["cell"], panel=case["panel"],
                split=case["split"], has_basis=bool(proof["solutions"]), order_errors=order_errors,
                false_admission=bool(records) and not proof["solutions"], **verdict)


def primary(row):
    return row["step"] == "65536:base:8"


def arm_summary(group):
    accepted = [r for r in group if r["success"] and r["has_basis"]]
    result = {k: sum(r[k] for r in group) for k in
              ("success", "contaminated", "incomplete", "false_admission", "refusal", "order_errors")}
    result.update(n=len(group), correct_sets=len(accepted),
                  misses=sum(r["has_basis"] and not r["success"] for r in group),
                  violations=sum(len(r["violations"]) for r in group),
                  statuses=dict(Counter(r["status"] for r in group)),
                  bytes_per_correct_set=sum(r["bytes"] for r in group)/len(accepted) if accepted else None)
    for field in ("choose_ns", "serialize_ns", "read_ns", "elapsed_ns", "rows", "queries"):
        result[field] = timing(r["cost"][field] for r in group if field in r["cost"])
    return result


def fold(scored, projects, ref, veto):
    main = [r for r in scored if primary(r) and r["project"] in projects]
    scores = {}
    eligible = []
    for arm in ("EXACT", "HYBRID"):
        rows = [r for r in main if r["arm"] == arm]
        hit, guard = [sum(r["success"] for r in rows if r["panel"] == panel) for panel in ("main", "guard")]
        failed = any(r["violations"] or r["status"] == "error" for r in rows)
        ns = sum(r["cost"]["elapsed_ns"] for r in rows if "elapsed_ns" in r["cost"])
        scores[arm] = dict(hit=hit, guard=guard, ns=ns, disqualified=failed or veto[arm])
        if not failed and not veto[arm]:
            eligible.append((-hit, -guard, ns, arm))
    if not ref:
        if not eligible:
            raise ValueError("no SQL variant passes mandatory checks")
        ref = min(eligible)[-1]
    matrix = {"main": Counter(), "guard": Counter()}
    differences = []
    exported = []
    for project in projects:
        for panel in ("main", "guard"):
            pair = [r for r in main if r["project"] == project and r["panel"] == panel]
            left, right = [unique((r for r in pair if r["arm"] == arm), lambda r: r["cell"])
                           for arm in ("FULL", ref)]
            if set(left) != {"rename", "chain", "scope", "independent"} or set(left) != set(right):
                raise ValueError("unbalanced cells")
            for cell, a in left.items():
                b = right[cell]
                if a["visible_hash"] != b["visible_hash"] or a["case"] != b["case"]:
                    raise ValueError("unpaired")
                matrix[panel][f'{int(a["success"])}{int(b["success"])}'] += 1
                if a["ids"] != b["ids"] or a["status"] != b["status"]:
                    differences.append(dict(project=project, panel=panel, case=a["case"],
                                            full=a["ids"], sql=b["ids"], equal_set=set(a["ids"]) == set(b["ids"])))
            exported.append(dict(metric="V" if panel == "main" else "V_guard", project=project,
                                 candidate="FULL", reference="SQL",
                                 a=mean(r["success"] for r in left.values()),
                                 b=mean(r["success"] for r in right.values()),
                                 violations=sum(len(r["violations"]) for r in (*left.values(), *right.values()))
                                 + int(veto["FULL"]) + int(veto[ref])))
    return dict(rows=exported, reference=ref, selection=scores, pairs=matrix, differences=differences)


def audit_profiles(profiles, observations):
    veto = dict(FULL=False, EXACT=False, HYBRID=False)
    variants = {"shared": "FULL", "exact": "EXACT", "hybrid": "HYBRID"}
    for profile in profiles:
        arms = ["FULL"] if profile["storage"] == "full" else ["EXACT", "HYBRID"]
        expected = profile["base_hash"]
        if profile["rc"] or any(profile.get(key, expected) != expected for key in ("before", "after", "restored")):
            for arm in arms:
                veto[arm] = True
            continue
        if profile["mode"] == "restart":
            for j, (case, variant) in enumerate(profile["tests"]):
                arm = variants[variant]
                obs = observations[profile["project"], case, f'{profile["size"]}:base:8', arm]
                for repeat in profile["repeat"][2*j:2*j+2]:
                    if obs["result"] != repeat["result"] or not repeat["stable"]:
                        veto[arm] = True
        else:
            for race in profile["races"]:
                if not race["blocked"] or race["after"]["result"] != {"status": "abstain", "records": []}:
                    veto[variants[race["variant"]]] = True
    return veto


def recalculate(root):
    manifest = json.loads((root / "manifest.json").read_bytes())
    for name, old in json.loads((root / "freeze.json").read_bytes())["inputs"].items():
        if sha256((root / name).read_bytes()).hexdigest() != old:
            raise ValueError(f"input drift: {name}")
    expected = unique(lines(root / "assignments.jsonl"), identify)
    observations = unique(lines(root / "events.jsonl"), identify)
    if expected.keys() != observations.keys():
        raise ValueError("missing or unexpected observation")
    cases = unique(lines(root / "cases.jsonl"), lambda c: (c["case"], c["visible_hash"]))
    proofs = unique(lines(root / "proofs.jsonl"), lambda c: (c["case"], c["visible_hash"]))
    if cases.keys() != proofs.keys():
        raise ValueError("certificate coverage")
    scored = []
    buckets = defaultdict(list)
    for key, entry in expected.items():
        obs = observations[key]
        if any(obs[k] != v for k, v in entry.items()):
            raise ValueError(f"assignment mismatch {key}")
        link = obs["case"], obs["visible_hash"]
        row = score(cases[link], proofs[link]["proof"], obs)
        scored.append(row)
        buckets["/".join(row[k] for k in ("split", "step", "arm", "panel"))].append(row)
    profiles = list(lines(root / "profiles.jsonl"))
    veto = audit_profiles(profiles, observations)
    projects = json.loads((root / "complete.json").read_bytes())["projects"]
    summary = dict(n=len(scored), projects=projects, veto=veto, status=manifest["mode"],
                   groups={name: arm_summary(group) for name, group in buckets.items()})
    if manifest["mode"] != "smoke":
        summary.update(fold(scored, projects, manifest["reference"], veto))
    examples = {}
    for label, condition in (("loss", lambda r: r["incomplete"]),
                             ("false_admission", lambda r: r["false_admission"])):
        candidates = [r for r in scored if condition(r) and r["step"].endswith(":base:8")]
        if candidates:
            shortest = min(candidates, key=lambda x: (int(x["step"].split(":")[0]), x["bytes"], identify(x)))
            examples[label] = observations[identify(shortest)]
    return summary, scored, examples


def save(root, out):
    summary, scored, examples = recalculate(root)
    out.mkdir(parents=True, exist_ok=True)
    write(out / "summary.json", summary)
    append(out / "scored.jsonl", *scored)
    write(out / "counterexamples.json", examples)
    if "rows" in summary:
        append(out / "rows.jsonl", *summary["rows"])
    print(pack({k: v for k, v in summary.items() if k not in ("groups", "differences", "projects")}).decode())
    return not any(summary["veto"].values())
