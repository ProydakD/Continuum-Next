"""Private study schedule, not a participant prompt. No model or network calls."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

K = (10, 25, 50, 100, 200)
ARMS = ("A", "B", "C", "D")
CONDITIONS = ARMS + ("D0", "D10")
STRATA = ("reuse", "revised", "unrelated", "novel")
EMPTY = hashlib.sha256(b"empty-v1").hexdigest()
MODEL = "gpt-6.3-astra"
SHA = "61f13c2b3430949ed0e5b94a2bad0f78268cba32"


def check(ok, error):
    if not ok:
        raise ValueError(error)


def norm(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def digest(obj):
    return hashlib.sha256(norm(obj).encode("utf-8")).hexdigest()


def unique(pairs):
    out = dict(pairs)
    check(len(out) == len(pairs), "duplicate JSON key")
    return out


def parse(data):
    return json.loads(data, object_pairs_hook=unique, parse_constant=lambda x: int(x))


def lines(path):
    return [parse(line) for line in Path(path).read_text(encoding="utf-8-sig").splitlines()]


def emit(rows):
    return "".join(norm(x) + "\n" for x in rows).encode("utf-8")


def hashed(s):
    return isinstance(s, str) and bool(re.fullmatch("[0-9a-f]{64}", s))


def design_ok(d):
    check(d["stage"] in ("field", "dev", "synthetic"), "template or unknown stage")
    check(d["baseline"] == SHA and d["model"] == MODEL and d["effort"] == "xhigh", "configuration")
    check(d["checkpoints"] == list(K) and d["probe_slots"] == 8, "horizon")
    check(type(d["seed"]) is int and type(d["cost_basis"]) is str and d["cost_basis"].strip(), "seed/cost")
    check(hashed(d["protocol_sha256"]) and hashed(d["cases_sha256"]), "freeze inputs")
    p = d["projects"]
    check(isinstance(p, list) and p and len(p) == len(set(p)) and all(
        re.fullmatch(r"[a-z0-9_-]{1,48}", j) for j in p), "projects")
    check(d["stage"] != "field" or len(p) >= 3, "at least three independent families for field")
    check(all(j.startswith("sim-") == (d["stage"] == "synthetic") for j in p), "stage mismatch")


def schedule(d, cases):
    design_ok(d)
    check(hashlib.sha256(emit(cases)).hexdigest() == d["cases_sha256"], "case list changed")
    by_key, seen, main_states = {}, set(), set()
    for c in cases:
        check(set(c) == {"project","step","slot","stratum","task","snapshot","judge"}, "private case metadata must be stored separately")
        project, step, slot = c["project"], c["step"], c["slot"]
        key = (project, step, slot)
        check(project in d["projects"] and type(step) is int and type(slot) is int and
              1 <= step <= 200 and (slot == 0 or (step in K and 1 <= slot <= 8)), "bad case")
        check(key not in by_key and c["task"] not in seen, "duplicate task")
        check(all(hashed(c[f]) for f in ("task", "snapshot", "judge")), "bad case digest")
        check(c["stratum"] in STRATA, "unknown stratum")
        if not slot:
            check((project, c["snapshot"]) not in main_states, "duplicate main state")
            main_states.add((project,c["snapshot"]))
        seen.add(c["task"])
        by_key[key] = c
    check(len(cases) == 240*len(d["projects"]), "missing cases")
    plan = []
    freeze = digest(d)
    for project in d["projects"]:
        prev = {a:None for a in CONDITIONS}
        wave = 0
        for t in range(1,201):
            end = next((k for k in K[1:] if k-9 <= t <= k), None)
            if end and t == end-9:
                prev["D10"] = None
            for slot in range(9 if t in K else 1):
                wave += 1
                case = by_key[project,t,slot]
                if slot:
                    check(case["snapshot"] == by_key[project,t,1]["snapshot"], "different probe snapshots")
                    if t < 200:
                        check(case["snapshot"] == by_key[project,t+1,0]["snapshot"], "probe not post-task")
                    else:
                        check((project,case["snapshot"]) not in main_states, "final probe before task 200")
                    if slot == 1:
                        check(Counter(by_key[project,t,s]["stratum"] for s in range(1,9)) ==
                              Counter({x:2 for x in STRATA}), "probe balance")
                roles = list(CONDITIONS if slot else ARMS)
                if end and not slot:
                    roles.append("D10")
                order = sorted(roles, key=lambda a:digest([d["seed"],project,t,slot,a]))
                for position, arm in enumerate(order,1):
                    role = "probe" if slot else ("rebuild" if arm == "D10" else "main")
                    parent = prev["D"] if t == 10 and slot and arm == "D10" else prev[arm]
                    attrs = dict(**case, arm=arm, role=role, wave=wave, position=position,
                                 parent=parent, freeze=freeze)
                    rid = digest(attrs)
                    plan.append(dict(**attrs, id=rid))
                    if not slot and arm != "A":
                        prev[arm] = rid
    check(len(plan) == 1080*len(d["projects"]), "schedule dimensions")
    return plan


def read_plan(root):
    root = Path(root)
    d = parse((root/"design.json").read_text(encoding="utf-8-sig"))
    plan = schedule(d, lines(root/"cases.jsonl"))
    check(emit(plan) == (root/"plan.jsonl").read_bytes(), "plan mismatch")
    return d, plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    parser.add_argument("--hash-only", action="store_true")
    opt = parser.parse_args()
    root = opt.directory
    d = parse((root/"design.json").read_text(encoding="utf-8-sig"))
    cases = lines(root/"cases.jsonl")
    print("cases_sha256", hashlib.sha256(emit(cases)).hexdigest())
    if opt.hash_only:
        return
    plan = schedule(d, cases)
    data = emit(plan)
    with (root/"plan.jsonl").open("xb") as f:
        f.write(data)
    print("plan_sha256", hashlib.sha256(data).hexdigest(), "assignments",len(plan))


if __name__ == "__main__":
    main()
