"""Проверка хронологии, следов отсева, артефактов и линейных переходов истории."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from field import (HERE, LAB, OUT, RESERVE, blocks, check_inputs, encode, git, ledger,
                   objects, patches, read, save, sha, source, strict)


def graph():
    origin = read(RESERVE / "git.json")
    assert origin["shallow"] == "false" and not origin["github"]["fork"]
    assert origin["github"]["full_name"] == origin["repo"] == "pandas-dev/pandas"
    assert origin["github"]["license"] == "BSD-3-Clause"
    all_nodes = {}
    for raw in git("log", "--format=%H %T %at %ct %P", origin["head"]).decode().splitlines():
        rev, tree, author, commit, *parents = raw.split()
        all_nodes[rev] = dict(tree=tree, at=int(author), ct=int(commit), parents=parents)
    history = source("history")
    assert history[-1]["rev"] == origin["head"]
    assert len(history) == origin["default_branch_commits"]
    known = set()
    for pos, entry in enumerate(history):
        node = all_nodes[entry["rev"]]
        assert pos == entry["index"] and all(entry[k] == node[k] for k in ("tree", "ct", "parents"))
        assert (node["parents"][0] == history[pos - 1]["rev"]) if pos else not node["parents"]
        todo = [entry["rev"]]
        times = []
        while todo:
            rev = todo.pop()
            if rev not in known:
                known.add(rev)
                times.append(min(all_nodes[rev]["at"], all_nodes[rev]["ct"]))
                todo.extend(all_nodes[rev]["parents"])
        entry.update(earliest=min(times), introduced=len(times), author=node["at"])
        assert (1420070400 <= node["ct"] < 1735689600) == (entry["outcome"] != "outside_window")
    assert len(known) == len(all_nodes) == read(RESERVE / "mining.json")["history_commits"]
    return history


def funnel(history, selected):
    original = {x["id"]: x for x in source("candidates")}
    screening = {x["id"]: x["outcome"] for x in source("screening")}
    dedup = {x["id"]: x["outcome"] for x in source("dedup_audit")}
    clock = {x["id"]: x["outcome"] for x in source("pr_timing_audit")}
    assert screening.keys() == original.keys()
    assert {k for k, v in screening.items() if v == "review_pool"} == dedup.keys()
    assert {k for k, v in dedup.items() if v == "keep"} == clock.keys()
    assert {k for k, v in clock.items() if v == "prior_to_git_and_pr"} == {c["id"] for c in selected}
    assert [c for c in reversed(source("deduplicated")) if clock[c["id"]] == "prior_to_git_and_pr"] == selected
    assert {x["id"]: x["outcome"] for x in source("withdrawals")} == {
        k: v for k, v in dedup.items() if v != "keep"
    }
    inventory = []
    for item in reversed(history):
        label = "r09-" + item["rev"][:16]
        note = dict(position=item["index"], rev=item["rev"], mining=item["outcome"])
        assert (item["outcome"] == "candidate") == (label in original)
        if label in original:
            assert original[label]["next_rev"] == item["rev"]
            note.update(id=label, screening=screening[label], dedup=dedup.get(label), timing=clock.get(label))
        inventory.append(note)
    ledger(OUT / "source-dispositions.jsonl", inventory)
    stages = Counter(x["mining"] for x in inventory)
    assert stages["candidate"] == len(screening)
    assert {k: v for k, v in stages.items() if k not in ("outside_window", "candidate")} == read(RESERVE / "mining.json")["rejections"]
    return dict(first_parent=len(history), in_window=len(history) - stages["outside_window"],
                mining=stages, screening=Counter(screening.values()), dedup=Counter(dedup.values()),
                timing=Counter(clock.values()), strict=len(selected),
                dispositions_sha256=sha((OUT / "source-dispositions.jsonl").read_bytes()))


def transitions(history, selected):
    saved = source("earlier_than_pr_transitions")
    assert len(saved) == len(selected)
    skipped = 0
    for pos, row in enumerate(saved):
        c = selected[-1 - pos]
        k = c["first_parent_index"]
        next_card = selected[-2 - pos] if pos + 1 < len(saved) else None
        after = next_card["first_parent_index"] - 1 if next_card else k
        assert after >= k and history[k - 1]["rev"] == c["pre_rev"]
        assert history[k]["rev"] == c["next_rev"]
        assert history[k]["tree"] == c["next_tree"] and history[k - 1]["tree"] == c["pre_tree"]
        assert history[k]["parents"][0] == c["pre_rev"]
        assert history[k]["ct"] == c["commit_timestamp"] >= history[k - 1]["ct"]
        assert history[k]["author"] == c["author_timestamp"]
        assert history[k]["earliest"] == c["earliest_git_timestamp"]
        assert history[k]["introduced"] == c["newly_reachable_commits"]
        assert row["id"] == c["id"] and row["position"] == pos + 1
        assert row["history_index"] == [k, after]
        assert [x["rev"] for x in history[k + 1:after + 1]] == row["bridge_first_parent"]
        assert row["pre_rev"] == c["pre_rev"] and row["fix_rev"] == c["next_rev"]
        assert row["after_rev"] == history[after]["rev"] and row["after_tree"] == history[after]["tree"]
        target = next_card["pre_manifest"] if next_card else c["fix_manifest"]
        assert row["after_manifest_sha256"] == target["manifest_sha256"]
        if next_card:
            assert next_card["pre_rev"] == row["after_rev"]
            assert next_card["commit_timestamp"] >= c["commit_timestamp"]
        skipped += after - k
    return dict(bridges=skipped, strict_start=selected[-1]["commit_timestamp"],
                strict_end=selected[0]["commit_timestamp"],
                commits_introduced=Counter(c["newly_reachable_commits"] for c in selected))


def timestamps(selected):
    issue_events = defaultdict(list)
    openings = defaultdict(list)
    merges = defaultdict(list)
    for name in ("issues", "prs", "pr_timing", "opening_titles"):
        digest = sha((RESERVE / (name + ".jsonl")).read_bytes())
        assert digest == read(RESERVE / (name + ".meta.json"))["sha256"]
    for row in source("issues"):
        if row["action"] == "opened":
            issue_events[row["number"]].append(row)
    for row in source("pr_timing"):
        if row["action"] == "opened":
            openings[row["number"]].append(row)
        elif row["action"] == "closed" and row["merge_sha"]:
            merges[row["merge_sha"]].append(row)
    prs = {(r["number"], r["merge_sha"]): r for r in source("prs")
           if r["action"] == "closed" and r["merged"] and r["merge_sha"]}
    evidence = {r["id"]: r for r in source("pr_timing_audit")}
    titles = {r["number"]: r for r in source("opening_titles")}
    events = []
    for c in selected:
        link = c["evidence"]
        issue = link["number"]
        assert c["prior_evidence"] == [issue] and issue_events[issue] == [link["opened"]]
        e = link["opened"]
        assert e["number"] == issue and e["created"] > 0 and e["file_hour"] > 0
        hour = datetime.fromtimestamp(e["file_hour"], tz=timezone.utc)
        assert link["event_source"] == f"https://data.gharchive.org/{hour:%Y-%m-%d}-{hour.hour}.json.gz"
        assert e["file_hour"] == titles[issue]["source_hour"]
        digest = sha(titles[issue]["opening_title"].encode())
        assert digest == e["title_sha256"] == titles[issue]["title_sha256"] == c["requirement_title_sha256"]
        bound = max(e["created"], e["updated"], e["file_hour"] + 3600)
        (pr,) = link["merged_prs"]
        assert link["relation"] == "merged_pr_closure"
        assert str(issue) in prs[(pr, c["next_rev"])]["refs"]
        (opened,) = openings[pr]
        (merged,) = merges[c["next_rev"]]
        assert merged["number"] == pr
        assert bound < min(c["earliest_git_timestamp"], opened["created"])
        audit = evidence[c["id"]]
        assert audit["issue_upper_bound"] == bound and audit["earliest_git"] == c["earliest_git_timestamp"]
        assert audit["prs"] == [pr] and audit["pr_opened"] == [opened["created"]]
        assert audit["same_head_observed"] == (opened["head"] == merged["head"])
        events.append(dict(id=c["id"], issue=issue, opened=e["created"], hour=e["file_hour"],
                           upper=bound, earliest_git=c["earliest_git_timestamp"], pr=pr,
                           pr_created=opened["created"], before_pr_seconds=opened["created"] - bound,
                           before_git_seconds=c["earliest_git_timestamp"] - bound,
                           pr_head=opened["head"], merged_head=merged["head"]))
    for key in ("issue", "pr", "id"):
        assert len({r[key] for r in events}) == len(events)
    for key in ("requirement_title_sha256", "code_delta_sha256", "patch_sha256"):
        assert len({r[key] for r in selected}) == len(selected)
    for key in ("normalized_title_sha256", "body_sha256"):
        assert len({r["evidence"]["opened"][key] for r in selected}) == len(selected)
    for key in ("pr_head", "merged_head"):
        assert all(re.fullmatch(r"[a-f0-9]{40}", r[key]) for r in events)
        request = b"".join(r[key].encode() + b"\n" for r in events)
        responses = git("cat-file", "--batch-check=%(objectname) %(objecttype)", request=request)
        for row, response in zip(events, responses.decode().splitlines(), strict=True):
            obj, typ = response.split()
            assert obj == row[key] and typ in ("commit", "missing")
            row[key + "_present"] = typ == "commit"
    ledger(OUT / "event-check.jsonl", events)
    return dict(timing_checked=len(events),
                min_gap_to_pr_seconds=min(r["before_pr_seconds"] for r in events),
                min_gap_to_git_seconds=min(r["before_git_seconds"] for r in events),
                opening_head_unavailable=sum(not r["pr_head_present"] for r in events),
                merged_head_unavailable=sum(not r["merged_head_present"] for r in events),
                opening_equals_closing_head=sum(r["pr_head"] == r["merged_head"] for r in events),
                event_sha256=sha((OUT / "event-check.jsonl").read_bytes()))


def license_check(selected):
    licenses = {}
    for oid, body in objects(c["license_files"]["LICENSE"]["oid"] for c in selected):
        normalized = re.sub(rb"\s+", b" ", body.lower())
        assert all(x in normalized for x in (
            b"redistribution and use in source and binary forms, with or without modification",
            b"redistributions of source code must retain",
            b"redistributions in binary form must reproduce",
            b"neither the name of the copyright holder nor the names",
            b"endorse or promote", b"without specific prior written permission",
            b"this software is provided by", b"disclaimed", b"in no event",
            b"even if advised of the possibility of such damage"))
        licenses[oid] = sha(body)
    for card in selected:
        assert card["license"] == "BSD-3-Clause" and list(card["license_files"]) == ["LICENSE"]
        license_info = card["license_files"]["LICENSE"]
        assert licenses[license_info["oid"]] == license_info["sha256"]
    return dict(unique_license_files=len(licenses),
                license_sha256_counts=Counter(c["license_files"]["LICENSE"]["sha256"] for c in selected))


def check_diffs(selected):
    limits = read(LAB / "roles/corpus/protocol.json")["maxima"]
    peripheral = Counter()
    mismatches = Counter()
    faults = {}
    for c, patch in zip(selected, patches(selected), strict=True):
        counts = {}
        for path, delta in blocks(patch):
            assert b"Binary files " not in delta and b"GIT binary patch" not in delta
            assert b"rename from " not in delta and b"rename to " not in delta
            assert b" 120000" not in delta and b" 160000" not in delta
            if b"\n@@ " not in delta:
                assert delta.startswith(b"new file mode 100644\n")
                assert c["outputs"][path]["bytes"] == 0
                counts[path] = (0, 0)
                continue
            hunk = delta[delta.index(b"\n@@ ") + 1:]
            counts[path] = (len(re.findall(rb"(?m)^\+", hunk)), len(re.findall(rb"(?m)^-", hunk)))
        prod, test, other = (c[key] for key in ("source_paths", "test_paths", "other_paths"))
        assert set(counts) == set(prod + test + other) and len(counts) == len(prod + test + other)
        assert all(p.startswith("pandas/core/") and p.endswith(".py") for p in prod)
        assert all("/tests/" in p and p.endswith(".py") for p in test)
        changed = sum(a + b for a, b in counts.values())
        production = sum(sum(counts[p]) for p in prod)
        added_test = sum(counts[p][0] for p in test)
        for key, value in (("changed_lines", changed), ("source_lines", production), ("test_lines_added", added_test)):
            if c[key] != value:
                mismatches[key] += 1
        assert len(counts) == c["changed_files"] <= limits["changed_files"]
        for total, code, tests in ((changed, production, added_test),
                                   (c["changed_lines"], c["source_lines"], c["test_lines_added"])):
            assert total <= limits["changed_lines"] and len(prod) <= limits["production_files"]
            assert limits["min_production_lines"] <= code <= limits["production_lines"]
            assert tests >= limits["min_added_test_lines"]
        peripheral.update(Path(p).suffix for p in other)
        unexpected = [p for p in other if not re.fullmatch(r"doc/source/.+\.(?:rst|txt)", p)]
        if unexpected:
            faults[c["id"]] = dict(paths=unexpected,
                status="native_template" if any(p.endswith(".pxi.in") for p in unexpected) else "outside_core_stub")
    ledger(OUT / "extra-paths.jsonl", (dict(id=k, **v) for k, v in faults.items()))
    return dict(patches_checked=len(selected), peripheral_suffixes=peripheral,
                deviations=Counter(v["status"] for v in faults.values()),
                different_numstat_vs_no_indent_heuristic=mismatches)


def main():
    check_inputs()
    history = graph()
    selected = strict()
    stats = dict(**funnel(history, selected), **transitions(history, selected),
                 **timestamps(selected), **license_check(selected), **check_diffs(selected))
    save(HERE / "history.json", stats)
    print(encode(stats).decode())


if __name__ == "__main__":
    main()
