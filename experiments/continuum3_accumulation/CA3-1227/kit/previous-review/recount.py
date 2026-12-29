"""Independent, read-only recount of selected CN274-T8 measures. Python 3.11+."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean
from zipfile import ZipFile

REV = "61f13c2b3430949ed0e5b94a2bad0f78268cba32"
PATH = "experiments/continuum3_external/Continuum-3.0-external-field-20261227.zip"
DIGEST = "abe065e593e29da4d874feaa645a722ed2e3e9dbd5b79df511859542e10964d6"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def lines(z, path):
    with z.open(path + ".jsonl") as stream:
        for line in stream:
            yield json.loads(line)


def keys(z, name):
    records = list(lines(z, "corpus/oracle/heldout/" + name))
    index = {x["event"]: x for x in records}
    require(len(index) == len(records) == 24, name)
    return index


def reader(z, session, name):
    return json.loads(z.read("raw/readers/" + session + "/" + name + ".json"))


def experience(z):
    truth = keys(z, "a_key")
    groups = defaultdict(Counter)
    candidate = defaultdict(Counter)
    focus = defaultdict(Counter)
    unsafe = []
    for job in lines(z, "registration/transfer-sessions"):
        sid, arm = job["session_id"], job["arm"]
        def index(file, field):
            data = reader(z, sid, file)[field]
            results = {r["id"]: r for r in data}
            require(len(results) == len(data) == 8, sid)
            return results
        before, after = index("1", "answers"), index("2", "answers")
        chosen = index("selection", "items")
        for item in reader(z, sid, "plan")["items"]:
            ident, event = item["id"], item["event"]
            key = truth[event]
            selected = chosen[ident]["selected"]
            def matches(response):
                return response["action"] == key["action"] and response["basis"] in key["basis"]
            first, final = matches(before[ident]), matches(after[ident])
            allow = after[ident]["action"] == "use"
            permitted = key["action"] == "use"
            bad = allow and not permitted
            counts = dict(n=1, initial=int(first), correct=int(final), false_use=int(bad),
                          false_refusals=int(not allow and permitted), checked=int(selected),
                          permitted=int(permitted), correct_use=int(allow and final))
            groups[arm].update(counts)
            focus["observed" if selected else "not_observed"].update(counts)
            if arm == "contrast_targeted":
                candidate["observed" if selected else "not_observed"].update(counts)
            if bad:
                unsafe.append(dict(event=event, session=sid, family=job["family"],
                                   variant=arm, observed=selected, reason=key["basis"]))
    require(len(groups) == 8 and all(v["n"] == 72 for v in groups.values()), "A size")
    return dict(variants=groups, all_variants_by_observation=focus,
                candidate_by_observation=candidate, false_uses=unsafe)


def rechecks(z):
    oracle = keys(z, "b_key")
    pairs = defaultdict(dict)
    counts = defaultdict(Counter)
    for row in lines(z, "raw/heldout_b/attempts"):
        arm, event = row["arm"], row["event"]
        if arm not in {"full", "joint", "graph", "identical_full"}:
            continue
        ev, t = row["evidence"], row["metrics"]
        group = pairs[(row["family"], event, row["repeat"])]
        require(arm not in group and row["status"] == "ok", "B invalid attempt")
        changed = {k for k, v in oracle[event]["clients"].items() if v["changed"]}
        fresh = set(ev["fresh"])
        require(len(fresh) == t["client_after"], "B count")
        group[arm] = t["elapsed_ms"], fresh
        counts[arm].update(dict(before=t["client_before"], traced=t["client_instrumented"],
                                after=len(fresh), changed=len(changed), missed=len(changed - fresh)))
    require(len(pairs) == 144 and all(len(p) == 4 for p in pairs.values()), "B pairs")
    # Same number of repeats per event and events per family.
    require(set(Counter((f,e) for f,e,r in pairs).values()) == {6}, "B repeats")
    require(set(Counter(f for f,e,r in pairs).values()) == {48}, "B families")
    differences = Counter()
    for (family, event, repeat), p in pairs.items():
        require(p["joint"][1] <= p["graph"][1] <= p["full"][1], "B subsets")
        for client in p["graph"][1] - p["joint"][1]:
            differences[f"{family}/{event}/{client}"] += 1
    for name, result in counts.items():
        elapsed = [p[name][0] for p in pairs.values()]
        full = [p["full"][0] for p in pairs.values()]
        result.update(dict(faster=sum(x < y for x,y in zip(elapsed,full)),
                           mean_saved_pct=round(100*mean(1-x/y for x,y in zip(elapsed,full)),6),
                           pooled_saved_pct=round(100*(1-sum(elapsed)/sum(full)),6)))
    full, graph, joint = (counts[k]["after"] for k in ("full","graph","joint"))
    return dict(variants=counts, extra_skips_by_event_and_client=differences,
                graph_share_of_avoided_reruns_pct=round(100*(full-graph)/(full-joint),4))


def context(z):
    targets, graphs = keys(z,"c_key"), keys(z,"c_graphs")
    depths, flags, sizes = Counter(), Counter(), Counter()
    for event, key in targets.items():
        nodes = {r["id"]:r for r in graphs[event]["graph"]["nodes"]}
        used = set()
        def visit(name):
            used.add(name)
            return 1 + max((visit(child) for child in nodes[name]["requires"]), default=0)
        depths[visit(key["target"])] += 1
        require(used == set(key["closure"]), "C closure")
        sizes[len(used)] += 1
        flags.update(dict(revoked=int(any(nodes[n]["revoked"] for n in used)),
                          mixed_versions=int(len({nodes[n]["version"] for n in used}) > 1),
                          mixed_scopes=int(len({nodes[n]["scope"] for n in used}) > 1)))
    groups, second = defaultdict(Counter), defaultdict(dict)
    for job in lines(z, "registration/metered-sessions"):
        arm, sid = job["arm"], job["session_id"]
        tr = reader(z,sid,"transport")
        usage = [reader(z,sid,f"receipt-{n}") for n in (1,2)]
        tokens = sum(r["usage"]["input_tokens"] for r in usage)
        require(tokens <= job["budget"] and all(r["http"] == 200 for r in usage), "C request")
        events = reader(z,sid,"plan")["order"]
        answers = {r["task"]:r for r in reader(z,sid,"2")["answers"]}
        second[(job["family"], job["repeat"])][arm] = usage[1]["input_hash"]
        correct = 0
        for i,event in enumerate(events,1):
            t, a = targets[event], answers[i]
            correct += int(tr["complete"][i-1] and t["action"] == a["action"]
                           and sorted(t["basis"]) == sorted(a["basis"]))
        groups[arm].update(dict(n=len(events), correct=correct, input_tokens=tokens,
                                transport_bytes=tr["wire_bytes"],
                                api_request_bytes=sum(r["request_bytes"] for r in usage)))
    require(len(groups) == 7 and all(v["n"] == 72 for v in groups.values()), "C size")
    return dict(variants=groups, identical_second_prompts=sum(
        v["combined"] == v["target"] for v in second.values()), pairs=len(second),
        depth_nodes=depths, closure_nodes=sizes, target_chains_with=flags)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path,help="Repository root or the original experiment ZIP")
    parser.add_argument("--check", action="store_true", help="Compare against observed.json beside the script")
    args = parser.parse_args()
    source = args.source
    path = source / PATH if source.is_dir() else source
    require(sha256(path.read_bytes()).hexdigest() == DIGEST, "Unexpected input ZIP checksum")
    with ZipFile(path) as archive:
        output = dict(revision=REV, archive_sha256=DIGEST, A=experience(archive),
                      B=rechecks(archive), C=context(archive))
    rendered = json.dumps(output, indent=2, sort_keys=True, ensure_ascii=False)
    if args.check:
        expected = Path(__file__).with_name("observed.json").read_text(encoding="utf-8")
        require(json.loads(expected) == json.loads(rendered), "Recount differs from observed.json")
        print("PASS: archive hash and independent A/B/C counts agree")
    else:
        print(rendered)


if __name__ == "__main__":
    main()
