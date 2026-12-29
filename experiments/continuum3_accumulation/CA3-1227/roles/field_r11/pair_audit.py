"""Static evidence only. Distinguish added diagnostic/type expectations from changed files."""
from collections import Counter
import re
from pathlib import PurePosixPath
from common import HERE, PRIVATE, BASELINES, batch, encode, fixtures, lines, read, save, series, sha
from bench import entries, verify_lock

EXTENSIONS = ("errors.txt", "types", "symbols")


def basename(path):
    return BASELINES + PurePosixPath(path).stem + "."


def audit():
    verify_lock()
    screening = {r["rank"]:r for r in lines("screen", HERE) if r.get("gate") == "review_lead"}
    picked = {r["rank"]:r for r in entries()}
    pool = lines("earlier_than_pr")[::-1]
    revisions = {}
    uses = Counter()
    for rank in screening:
        c = pool[rank - 1]
        assert len(fixtures(c)) == len({basename(p) for p in fixtures(c)})
        for p in fixtures(c):
            uses[p] += 1
            base = basename(p)
            for version in (c["pre_rev"], c["next_rev"]):
                for ext in EXTENSIONS:
                    revisions[version + ":" + base + ext] = True
    resolved = batch(revisions)
    relevant = sorted({v["oid"] for k, v in resolved.items()
                       if not k.endswith(".symbols") and v["bytes"] <= 2_000_000})
    blobs = batch(relevant, True)
    results = []
    selected = []
    seen = set()
    for rank, record in screening.items():
        c = pool[rank - 1]
        inputs = fixtures(c)
        error_edits = set()
        type_edits = set()
        reasons = Counter()
        known = set()
        total = 0
        all_types = set()
        all_codes = []
        for p in inputs:
            before, after = c["pre_rev"], c["next_rev"]
            if p not in c["inputs"]:
                reasons["new_input"] += 1
            if uses[p] > 1:
                reasons["shared_input_path"] += 1
            if p in seen:
                reasons["also_changed_later"] += 1
            seen.add(p)
            base = basename(p)
            present = []
            for ext in EXTENSIONS:
                name = base + ext
                known.add(name)
                original = resolved.get(before + ":" + name)
                changed = resolved.get(after + ":" + name)
                if name in c["test_paths"]:
                    assert original != changed and changed == c["outputs"][name]
                if not changed:
                    continue
                present.append(ext)
                if original == changed:
                    reasons["unchanged_" + ext.split(".")[0]] += 1
                if ext == "symbols":
                    continue
                if changed["oid"] not in blobs or original and original["oid"] not in blobs:
                    reasons["snapshot_over_size_limit"] += 1
                    continue
                old = blobs[original["oid"]].decode("utf-8-sig") if original else ""
                new = blobs[changed["oid"]].decode("utf-8-sig")
                if ext == "types":
                    pattern = re.compile(r"(?m)^(>[^\r\n]+ : [^\r\n]+)")
                    before_set, after_set = Counter(pattern.findall(old)), Counter(pattern.findall(new))
                    if before_set != after_set:
                        type_edits.add(p)
                    all_types.update(after_set)
                else:
                    pattern = re.compile(r"(?m)^[^\r\n(]+\((\d+),(\d+)\): error TS(\d+):")
                    before_set = Counter(int(t[2]) for t in pattern.findall(old))
                    after_set = Counter(int(t[2]) for t in pattern.findall(new))
                    if before_set != after_set:
                        error_edits.add(p)
                    all_codes.extend(after_set.elements())
            if present:
                total += 1
        neighbor = [p for p in c["test_paths"] if p.startswith(BASELINES)
                    and p.endswith((".types", ".symbols", ".errors.txt")) and p not in known]
        if neighbor:
            reasons["other_baseline_changed"] += len(neighbor)
        results.append(dict(key=record["key"], rank=rank, changed_inputs=len(inputs),
                            any_matching_baseline=total, flags=dict(reasons),
                            code_delta=len(error_edits), type_delta=len(type_edits),
                            either_delta=len(error_edits | type_edits)))
        if rank in picked:
            probes = read(PRIVATE / "cases" / record["key"] / "hidden.json")["probes"]
            pair = probes["pair"]
            typed = [f">{n} : {v}" in all_types for n,v in pair["types"].items()]
            selected.append(dict(key=record["key"], rank=rank, selected_types=len(typed),
                                 found_types=sum(typed), full_codes=sorted(all_codes)==sorted(pair["diagnostics"]),
                                 unchanged_error_snapshot=bool(reasons["unchanged_errors"]),
                                 selected_codes=len(pair["diagnostics"]), historical_codes=len(all_codes)))
    counts = dict(
        leads=len(results), materialized_baselines=len(resolved),
        pairs=sum(r["any_matching_baseline"] for r in results), distinct_inputs=len(uses),
        recurring_paths=sum(n>1 for n in uses.values()), most_edits=max(uses.values()),
        changed_inputs=sum(uses.values()),
        flags=Counter(key for r in results for key in r["flags"]),
        signals=Counter(("E" if r["code_delta"] else "") + ("T" if r["type_delta"] else "") or "neither"
                        for r in results),
        technical=dict(count=len(selected), selected_types=sum(t["selected_types"] for t in selected),
                       found_types=sum(t["found_types"] for t in selected),
                       mismatched_code_sets=[t["rank"] for t in selected if not t["full_codes"]],
                       unchanged_errors=sum(t["unchanged_error_snapshot"] for t in selected)),
        method=sha((HERE / "audit-method.md").read_bytes()),
    )
    series(HERE / "pair-audit.jsonl", results)
    series(HERE / "technical-pairs.jsonl", selected)
    save(HERE / "pair-audit.json", encode(counts))
    print(counts)


if __name__ == "__main__":
    audit()
