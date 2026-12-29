"""Replay the static gate. No third-party execution; all raw data remain private."""
from collections import Counter, defaultdict
from datetime import datetime, UTC
from pathlib import PurePosixPath
import re
from common import (
    HERE, ROOT, PRIVATE, POOL, BASELINES, TOPIC, batch, encode, fixtures, git, lines,
    public_key, read, registered, save, series, sha
)


def labels():
    result = {}
    for line in (HERE / "title-review.txt").read_text("utf-8").splitlines():
        if line.startswith("#"):
            continue
        start, *codes = line.split()
        assert int(start) == len(result) + 1 and set(codes) <= set("RUXCPQ")
        for code in codes:
            result[len(result) + 1] = code
    return result


def topology(history):
    tip = read(POOL / "git.json")["head"]
    assert git("rev-parse", "HEAD").decode().strip() == tip == history[-1]["rev"]
    raw = git("log", "--no-show-signature", "--format=%H %T %at %ct %P", tip)
    commits = {}
    for line in raw.decode().splitlines():
        rev, tree, author, commit, *parents = line.split()
        commits[rev] = tree, int(author), int(commit), parents
    seen = set()
    bounds = []
    for i, h in enumerate(history):
        tree, _, ct, parents = commits[h["rev"]]
        assert (i, tree, ct, parents) == (h["index"], h["tree"], h["ct"], h["parents"])
        assert (not i and not parents) or h["parents"][0] == history[i - 1]["rev"]
        stack = [h["rev"]]
        clocks = []
        while stack:
            rev = stack.pop()
            if rev in seen:
                continue
            seen.add(rev)
            _, author, commit, older = commits[rev]
            clocks.append(min(author, commit))
            stack.extend(older)
        bounds.append((min(clocks), len(clocks)))
    assert len(seen) == len(commits)
    return bounds


def bridge(cards, history):
    result = []
    for i, c in enumerate(cards):
        start = c["first_parent_index"]
        end = cards[i + 1]["first_parent_index"] - 1 if i + 1 < len(cards) else start
        assert start <= end and c["pre_rev"] == history[start - 1]["rev"]
        assert c["next_rev"] == history[start]["rev"]
        assert history[start - 1]["tree"] == c["pre_tree"] and history[start]["tree"] == c["next_tree"]
        after = cards[i + 1]["pre_manifest"] if i + 1 < len(cards) else c["fix_manifest"]
        assert after["rev"] == history[end]["rev"]
        result.append(dict(
            id=c["id"], position=i + 1, pre_rev=c["pre_rev"], fix_rev=c["next_rev"],
            history_index=[start, end], bridge_first_parent=[r["rev"] for r in history[start + 1:end + 1]],
            after_rev=history[end]["rev"], after_tree=history[end]["tree"],
            after_manifest_sha256=after["manifest_sha256"]
        ))
    return result


def indexed(name):
    source = lines(name)
    keyed = {r["id"]: r for r in source}
    assert len(source) == len(keyed)
    return keyed


def clocks(history, cards):
    bounds = topology(history)
    opened = defaultdict(list)
    merged = defaultdict(set)
    for row in lines("pr_timing"):
        if row["action"] == "opened":
            opened[row["number"]].append(row["created"])
        elif row["merge_sha"]:
            merged[row["merge_sha"]].add(row["number"])
    issues = defaultdict(list)
    for row in lines("issues"):
        if row["action"] == "opened":
            issues[row["number"]].append(row)
    titles = {r["number"]: r for r in lines("opening_titles")}
    requirements = indexed("requirements")
    expected = indexed("pr_timing_audit")
    earlier = []
    numbers = set()
    for c in cards:
        idx = c["first_parent_index"]
        assert bounds[idx] == (c["earliest_git_timestamp"], c["newly_reachable_commits"])
        assert 1420070400 <= c["commit_timestamp"] < 1735689600
        assert c["commit_timestamp"] == history[idx]["ct"] >= history[idx - 1]["ct"]
        evidence = c["evidence"]
        n = evidence["number"]
        ev = evidence["opened"]
        assert n not in numbers and issues[n] == [ev]
        numbers.add(n)
        assert titles[n]["source_hour"] == ev["file_hour"]
        req = requirements[c["id"]]
        assert req["title"] == titles[n]["opening_title"] and req["number"] == n
        assert sha(req["title"].encode()) == ev["title_sha256"] == c["requirement_title_sha256"]
        expected_hour = datetime.fromtimestamp(ev["file_hour"], UTC).strftime("%Y-%m-%d-%H")
        assert evidence["event_source"].split("/")[-1] == expected_hour[:-2] + str(int(expected_hour[-2:])) + ".json.gz"
        upper = max(ev["created"], ev["updated"], ev["file_hour"] + 3600)
        assert upper < bounds[idx][0] and evidence["event_precedes_change"] is True
        prs = sorted(merged[c["next_rev"]] | set(evidence["merged_prs"]))
        times = [t for p in prs for t in opened[p]]
        if not prs:
            outcome = "direct_no_pr_clock"
        elif any(len(opened[p]) != 1 for p in prs):
            outcome = "missing_or_ambiguous_opening"
        elif min(times) <= upper:
            outcome = "hour_bound_not_before_pr"
        else:
            outcome = "prior_to_git_and_pr"
            earlier.append(c)
        record = expected[c["id"]]
        assert (upper, times, prs, outcome) == (
            record["issue_upper_bound"], record["pr_opened"], record["prs"], record["outcome"]
        )
    assert earlier == lines("earlier_than_pr")
    assert bridge(earlier, history) == lines("earlier_than_pr_transitions")
    return expected, earlier


def check_inputs(cards):
    protocol = read(ROOT / "roles/corpus/protocol.json")
    limits = protocol["maxima"]
    specs = set()
    for c in cards:
        assert c["license"] == "Apache-2.0" and c["license"] in protocol["admissible"]
        assert c["changed_files"] <= limits["changed_files"] and c["changed_lines"] <= limits["changed_lines"]
        assert len(c["source_paths"]) <= limits["production_files"]
        assert limits["min_production_lines"] <= c["source_lines"] <= limits["production_lines"]
        assert c["test_lines_added"] >= limits["min_added_test_lines"]
        assert not set(c["source_paths"]) & set(c["test_paths"])
        for rev in (c["pre_rev"], c["next_rev"]):
            specs.update(rev + ":" + p for p in ["LICENSE.txt", *c["source_paths"], *c["test_paths"]])
    actual = batch(sorted(specs))
    expected_license = sha((PRIVATE / "bootstrap/LICENSE.txt").read_bytes())
    license_ids = set()
    for c in cards:
        for rev, field in ((c["pre_rev"], "inputs"), (c["next_rev"], "outputs")):
            license_ids.add(actual[rev + ":LICENSE.txt"]["oid"])
            assert c["license_files"]["LICENSE.txt"]["sha256"] == expected_license
            for p in [*c["source_paths"], *c["test_paths"]]:
                assert actual.get(rev + ":" + p) == c[field].get(p)
    for raw in batch(sorted(license_ids), True).values():
        assert sha(raw) == expected_license and b"Apache License" in raw and b"Version 2.0" in raw
    return expected_license


def fixture_stats(cards):
    names = {}
    for c in cards:
        for path in fixtures(c):
            base = BASELINES + PurePosixPath(path).stem + "."
            for ext in ["errors.txt", "types", "symbols"]:
                ref = base + ext
                if ref in c["test_paths"]:
                    names.setdefault(c["id"], {}).setdefault(path, []).append(ref)
    oids = set()
    for c in cards:
        for path, refs in names.get(c["id"], {}).items():
            oids.update(c["outputs"][p]["oid"] for p in [path, *refs])
    blobs = batch(sorted(oids), True)
    stats = {}
    for c in cards:
        values = names.get(c["id"], {})
        count = 0
        errors = types = symbols = filtered = False
        for path, refs in values.items():
            text = blobs[c["outputs"][path]["oid"]].decode("utf-8-sig")
            filtered |= bool(TOPIC.search(text))
            if not text.strip():
                continue
            paired = False
            for ref in refs:
                snapshot = blobs[c["outputs"][ref]["oid"]].decode("utf-8-sig")
                has_error = ref.endswith(".errors.txt") and bool(re.search(r"\): error TS\d+:", snapshot))
                has_type = ref.endswith(".types") and bool(re.search(r"(?m)^>[^\r\n]+ : [^\r\n]", snapshot))
                has_symbol = ref.endswith(".symbols") and bool(re.search(r"(?m)^>[^\r\n]+ : [^\r\n]", snapshot))
                errors |= has_error
                types |= has_type
                symbols |= has_symbol
                paired |= has_error or has_type or has_symbol
            count += int(paired)
        stats[c["id"]] = dict(
            changed_inputs=len(fixtures(c)), matched_names=len(values), populated_pairs=count,
            error_lines=errors, type_lines=types, symbol_lines=symbols, input_topic_review=filtered,
            extra_compiler_file=any(p.startswith("src/compiler/") for p in c["other_paths"]),
            links=bool(c["pre_manifest"]["links"] or c["pre_manifest"]["submodules"])
        )
    return stats


def status(label, stats):
    if label != "R":
        return {"U": "title_underspecified", "X": "outside_review", "P": "opening_fragment",
                "Q": "topic_filter", "C": "crash_or_resource"}[label]
    if stats["input_topic_review"]:
        return "input_needs_topic_review"
    if not stats["populated_pairs"]:
        return "no_populated_pair"
    if stats["extra_compiler_file"]:
        return "other_compiler_file_outside_allowlist"
    return "review_lead"


def main():
    registered()
    history = lines("history")
    chronology, cards = clocks(history, lines("deduplicated"))
    license_hash = check_inputs(cards)
    static = fixture_stats(cards)
    ranks = {c["id"]: k for k, c in enumerate(reversed(cards), 1)}
    ratings = labels()
    assert len(ranks) == len(ratings)
    screen = indexed("screening")
    dedup = indexed("dedup_audit")
    records = []
    keys = {}
    for card in sorted(lines("candidates"), key=lambda c: -c["first_parent_index"]):
        cid = card["id"]
        key = public_key(card)
        assert key not in keys
        keys[key] = cid
        r = dict(key=key, source_status=card["status"], source_test=card["test_signal"],
                 screening=screen[cid]["outcome"], dedup=dedup.get(cid, {}).get("outcome"),
                 timing=chronology.get(cid, {}).get("outcome"), rank=ranks.get(cid))
        if r["rank"]:
            r.update(static[cid])
            r["title_review"] = ratings[r["rank"]]
            r["gate"] = status(r["title_review"], static[cid])
        records.append(r)
    accepted = {keys[r["key"]] for r in records if r.get("gate") == "review_lead"}
    leads = [c for c in cards if c["id"] in accepted]
    lead_bridge = bridge(leads, history)
    filtered = [r for r in records if r["rank"]]
    report = dict(
        intake=len(records), repo=read(POOL / "git.json")["head"], agreement=True,
        screening=Counter(r["screening"] for r in records),
        deduplication=Counter(r["dedup"] for r in records if r["dedup"]),
        timing=Counter(r["timing"] for r in records if r["timing"]),
        strict=len(filtered), title_review=Counter(r["title_review"] for r in filtered),
        strict_skipped_first_parents=sum(len(t["bridge_first_parent"]) for t in lines("earlier_than_pr_transitions")),
        lead_skipped_first_parents=sum(len(t["bridge_first_parent"]) for t in lead_bridge),
        gate=Counter(r["gate"] for r in filtered), root_license_sha256=license_hash,
        pair_signals={group: dict(
            count=len(group_rows), signals=Counter(r["source_test"] for r in group_rows),
            flags={k: sum(bool(r[k]) for r in group_rows) for k in static[cards[0]["id"]]},
            pairs=sum(r["populated_pairs"] for r in group_rows),
            patterns=Counter("".join(ch for ch, col in [("E", "error_lines"), ("T", "type_lines"), ("S", "symbol_lines")] if r[col]) or "none" for r in group_rows)
        ) for group, group_rows in [
            ("strict", filtered), ("potential_title", [r for r in filtered if r["title_review"] == "R"]),
            ("review_lead", [r for r in filtered if r["gate"] == "review_lead"])
        ]}
    )
    save(PRIVATE / "keys.json", encode(keys))
    series(PRIVATE / "lead-transitions.jsonl", lead_bridge)
    series(HERE / "screen.jsonl", records)
    save(HERE / "screen.json", encode(report))
    print(report)


if __name__ == "__main__":
    main()
