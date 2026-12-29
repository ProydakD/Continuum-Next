"""Replay static evidence only; no source checkout, participant data or execution of historical code."""
from collections import Counter
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import openings as source
import snapshots as snap

from openings import LAB, PC, OWN, HERE, FOCUS, DIRECTION, digest, encode, read_rows


def require(condition, label):
    if not condition:
        raise ValueError(f"Evidence mismatch: {label}")


def read(path):
    return json.loads(path.read_bytes())


def keyed(path, field="step"):
    rows = read_rows(path)
    result = {x[field]: x for x in rows}
    require(len(rows) == len(result), path.name)
    return result


def git_chain(edges):
    first = edges[1]["pre_rev"]
    last = edges[200]["next_rev"]
    refs = []
    previous = first
    for step, e in edges.items():
        require(previous == e["pre_rev"], step)
        refs.extend([e["next_rev"], *e["bridge_first_parent"]])
        previous = refs[-1]
        require(previous == e["after_rev"], step)
    require(len(set(refs)) == len(refs) == 6409 and previous == last, "chain")
    history = snap.git("log", "--first-parent", "--format=%H %at %ct %P", f"{first}..{last}").decode()
    graph = [row.split() for row in reversed(history.splitlines())]
    require([h[0] for h in graph] == refs, "first parent")
    parents = {h[0]: h for h in graph}
    earliest = {}
    for step in FOCUS:
        e = edges[step]
        _, author, commit, *prior = parents[e["next_rev"]]
        require(prior == [e["pre_rev"]], ("single Git parent", step))
        earliest[step] = min(int(author), int(commit))
    return earliest


def endpoints():
    openings = read(OWN / "openings.json")
    closures = read(OWN / "closures.json")
    by_pr = source.closure_map()
    require(openings["query"] == digest(source.query(source.source_map()).encode()), "issue query")
    require(closures["query"] == digest(source.closure_query(by_pr).encode()), "closure query")
    issues = {int(k): row for k, row in openings["entries"].items()}
    require(set(issues) == set(FOCUS), "issues")
    events = {}
    for row in closures["entries"]:
        step = by_pr[row["number"]]
        key = step, row["action"]
        require(step == row["step"] and key not in events, key)
        events[key] = row
    require(len(events) == 33 and (188, "opened") not in events, "PR date coverage")
    return issues, events


def match_source(step, issue, events, review, meta, item, earliest):
    ref = item["evidence"]["opened"]
    proof = review["proof"]
    for field in ("number", "file_hour", "body_sha256", "title_sha256", "created", "updated"):
        require(issue[field] == ref[field] == proof["hour" if field == "file_hour" else field], (step, field))
    require(digest(meta["requirement"]["title"].encode()) == issue["title_sha256"], step)
    cutoff = max(issue["created"], issue["updated"], issue["file_hour"]+3600)
    require(ref["action"] == "opened" and earliest == proof["earliest_git"] > cutoff, step)
    closed = events[step, "closed"]
    require(closed["merged"] == 1 and closed["refers"] and
            closed["merge_commit_sha"] == item["next_rev"], ("closure", step))
    start = events.get((step, "opened"))
    delay = None
    if start:
        delay = start["created"] - max(issue["created"], issue["updated"])
        require(delay > 0 and start["created"] == proof["pr_start"], ("PR order", step))
    else:
        require(proof["pr_start"] is None, step)
    return dict(git_gap=earliest-cutoff, pr_gap=delay)


def matches(step, text, issue):
    if step not in source.INPUTS:
        return []
    lo, hi = source.INPUTS[step]
    length = hi-lo+1
    lines = text.replace("\r", "").split("\n")
    found = []
    for pos in range(len(lines)-length+1):
        block = "\n".join(lines[pos:pos+length])
        if digest(block.encode()) == issue["input_sha256"]:
            found.append([pos+1, "literal"])
        elif digest(snap.compact(block).encode()) == issue["compact_sha256"]:
            found.append([pos+1, "compact"])
    return found


def matrices(meaning, edges, evidence, corpus, starts):
    active = (LAB / "roles/bridge_r02/ACTIVE").read_text().strip()
    require(re.fullmatch("[0-9a-f]{64}", active), "index")
    data = (LAB / "private/bridge_r02/inventory" / f"{active}.json").read_bytes()
    require(digest(data) == active, "bridge")
    cards = {r["id"]: r for r in json.loads(data)["cards"]}
    tasks = keyed(PC / "task-ledger.jsonl")
    selected = {}
    cases = {}
    issues, events = endpoints()
    logs = {}
    for step, row in meaning.items():
        key = row["id"]
        pos = row["position"]
        item = corpus[pos-1]
        rec = evidence[key]
        bridge = cards[key]
        root = LAB / "private/field_r02/cases" / key
        path = LAB / f"roles/field_r02/repaired/{pos}.json"
        if path.is_file():
            meta = read(root / "repaired/meta.json")
        else:
            path = LAB / f"roles/field_r02/results/{pos}.json"
            meta = read(root / "meta.json")
        pack = read(root / "hidden/tests.json")
        trial = read(path)
        require(digest(path.read_bytes()) == rec["record"] and trial["verified"], ("matrix", step))
        require(digest(encode(meta)) == rec["meta"] == bridge["meta"] == trial["meta"], ("meta", step))
        require(digest(encode(pack)) == meta["oracle"]["acceptance"] == bridge["acceptance"], ("oracle", step))
        require(trial["id"] == key == edges[step]["id"] == item["id"] == meta["id"] == tasks[step]["id"], step)
        require(pos == edges[step]["position"] == bridge["position"] == meta["position"], step)
        for field in ("next_rev", "pre_rev"):
            require(meta[field] == item[field] == edges[step][field], (field, step))
        require(bridge["next_rev"] == item["next_rev"], step)
        task = bridge["task"]
        require(task == row["task"] == tasks[step]["task"] and re.fullmatch("[0-9a-f]{64}", task), step)
        text = (LAB / "private/bridge_r02/tasks" / f"{task}.txt").read_bytes()
        require(digest(text) == task, ("bridge task", step))
        examples = pack["regression"]
        expected = [digest(w["output"].encode()) for w in [pack["sentinel"], *examples, *pack["control"]]]
        require(trial["expected"] == expected, step)
        observations = {}
        for variant in ("pre", "reference", "negative"):
            result = trial["observations"][variant]
            attempts = result["attempts"]
            require(result["exit"] == 0 and len(attempts) == 3 and
                    attempts[0] == attempts[1] == attempts[2] and len(attempts[0]) == len(expected), step)
            misses, changed = [], []
            for n, (stamp, target) in enumerate(zip(attempts[0], expected)):
                if stamp != {"first": target, "second": target}:
                    require(n != 0 and variant != "reference", (variant, step))
                    if n <= len(examples):
                        misses.append(n-1)
                        if stamp.get("first") != stamp.get("second"):
                            changed.append(n-1)
            require(bool(misses) == (variant != "reference"), (variant, step))
            observations[variant] = dict(misses=misses, changed=changed)
        common = sorted(set(observations["pre"]["misses"]) & set(observations["negative"]["misses"]))
        index = row["witness"]["index"]
        require(index in common and common == [w["index"] for w in rec["witnesses"]], ("joint", step))
        selected[step] = examples[index]
        require(digest(encode(examples[index])) == row["witness"]["fingerprint"], ("witness", step))
        if step in FOCUS:
            issue = issues[step]
            result = match_source(step, issue, events, rec, meta, item, starts[step])
            require(all(issue[k] == tasks[step][k] for k in ("body_sha256", "title_sha256")), step)
            scans = [matches(step, w["input"], issue) for w in examples]
            result.update(source_lines=scans, reactions=observations, joint=common, count=len(examples))
            logs[step] = result
            cases[step] = examples
    return selected, cases, issues, logs


def focus_checks(examples, selected, issues, edges, logs):
    special = [(edges[74]["next_rev"], snap.snapshot("markdown_word")),
               (edges[143]["next_rev"], snap.snapshot("comments")),
               (edges[86]["pre_rev"], "src/language-css/parser-postcss.js")]
    archive = snap.contents(special + [(edges[s]["next_rev"], w["snapshot_path"])
                                       for s in FOCUS for w in examples[s]])
    for s in FOCUS:
        for index, w in enumerate(examples[s]):
            blob = archive[edges[s]["next_rev"], w["snapshot_path"]][1]
            require(any(k == w["key"] and out == w["output"] for k, _, _, out in snap.entries(blob)),
                    ("Git test", s, index))

    md, comments, css = (archive[key][1] for key in special)
    require(any(matches(74, txt, issues[74]) and matches(74, out, issues[74])
                for _, _, txt, out in snap.entries(md)), "Markdown alternate")
    snippets = [(inp, out) for _, _, inp, out in snap.entries(comments)
                if "var a = { /* comment */" in inp]
    require(len(snippets) == 4 and len(Counter(out for _, out in snippets)) == 2, "object pair")
    for out, count in Counter(out for _, out in snippets).items():
        require(count == 2 and len({re.sub(r" +\n", "\n", i) for i, o in snippets if o == out}) == 1
                and len({i for i, o in snippets if o == out}) == 2, "object whitespace")
    # Inspect the dispatch criterion as text, not by running the historical regexp or JS.
    require("IS_POSSIBLY_SCSS.test(text)" in css and "|#){" in css
            and "#{" in selected[86]["input"] and selected[86]["options"]["parser"] == "css",
            "SCSS dispatch marker")
    require({s for s in FOCUS if any(logs[s]["source_lines"])} == {24, 25, 84, 86, 132, 179, 190},
            "input overlap")
    require({s for s in FOCUS if any(k == "literal" for group in logs[s]["source_lines"] for _, k in group)}
            == {24, 25, 84, 179, 190}, "literal overlap")
    require(logs[24]["joint"] == [3] and 0 in logs[24]["reactions"]["pre"]["misses"], 24)
    require("=> (" in selected[25]["output"] and selected[25]["output"].count("),\n") == 2, 25)
    require(not any("## " in w["input"] for w in examples[74]) and
            r"\_\_" in examples[74][7]["output"] and 7 in logs[74]["joint"], 74)
    require(selected[84]["input"].splitlines()[:6] == selected[84]["output"].splitlines()[:6], 84)
    require(".extend.attr(" in selected[93]["input"] and "attrs" not in selected[93]["input"], 93)
    require(examples[105][7]["options"]["parser"] == "babylon" and 7 in logs[105]["joint"]
            and examples[105][8]["input"] == selected[36]["input"]
            and snap.lines(selected[36]["output"], 50, 51) in examples[105][8]["output"], 105)
    for s in (109, 132, 188):
        require(all(0 in logs[s]["reactions"][k]["changed"] for k in ("pre", "negative")), s)
    require("once or twice" in issues[109]["lines"][0] and
            re.search(r"\) // [^\n]+\n\{", selected[109]["input"]), 109)
    require(issues[131]["alias_count"] == 1 and
            not re.search(r"import |default as", selected[131]["input"]), 131)
    require("// Comment\n      ?." in selected[132]["output"], 132)
    require(logs[133]["joint"] == [2] and "((keyof" in examples[133][2]["input"] and
            "((number | string))" in examples[133][3]["input"] and
            "extends ((" in examples[133][4]["input"] and
            all(n in logs[133]["reactions"]["pre"]["misses"] for n in (2, 3, 4)), 133)
    require(selected[143]["options"]["insertPragma"] and selected[143]["options"]["parser"] == "flow",
            143)
    old = archive[edges[165]["next_rev"], selected[165]["snapshot_path"]][1]
    require(all(w["options"]["parser"] == "typescript" for w in examples[165])
            and '<symbol>' in selected[165]["output"] and 'parsers: ["typescript", "flow"' in old
            and 'both "typescript" and "flow"' in issues[165]["lines"][27], 165)
    require(issues[179]["width"] == "120" and selected[179]["options"]["printWidth"] == 80
            and "}(" in selected[179]["input"].splitlines()[2]
            and "}\n    (" in selected[179]["output"] and "}(" in selected[179]["output"], 179)
    require(issues[188]["lines"][35].strip().startswith("//") and
            issues[188]["lines"][36].strip().startswith("//") and
            all(w["input"].count("//") == 1 for w in examples[188]), 188)
    require("@satisfies" in selected[190]["output"] and "*/ ({" in selected[190]["output"], 190)
    require(selected[192]["input"].count("<script") == 10 and
            selected[192]["input"].split('lang="ts"')[0].count("<script") == 7 and
            "(x as number)" in selected[192]["output"], 192)
    return [dict(rev=r, path=p, blob=archive[r, p][0]) for r, p in special]


def decisions(meaning, issues):
    records = (HERE / "ledger.tsv").read_text(encoding="utf-8").splitlines()
    notes = (OWN / "source-notes.tsv").read_text(encoding="utf-8").splitlines()
    require(len(records) == 18 and len(notes) == 17, "decision count")
    result = {}
    for step, text, source_text in zip(FOCUS, records[1:], notes):
        n, lines, prior, direction, verdict, question, evidence, link = text.split("\t")
        s, source_rows, confidence, wording = source_text.split("\t")
        require(n == s == str(step) and lines == source_rows and len(wording) > 40, step)
        require(prior == str(meaning[step]["ancestor"] or "-"), step)
        require((direction == "yes") == meaning[step]["needs_acceptance_direction"] == (step in DIRECTION), step)
        for group in lines.split(","):
            aa, *bb = map(int, group.split("-"))
            require(1 <= aa <= (bb[0] if bb else aa) <= len(issues[step]["lines"]), step)
        require(min(map(len, (question, evidence, link))) > 25, step)
        result[step] = dict(verdict=verdict, origin=confidence)
    return result


def perform():
    meaning = keyed(PC / "meaning.jsonl")
    edges = keyed(PC / "transitions.jsonl")
    spans = keyed(PC / "extra-spans.jsonl")
    require(list(meaning) == list(edges) == list(range(1, 201)), "order")
    require(tuple(s for s in meaning if meaning[s]["needs_acceptance_direction"]) == DIRECTION, "six")
    marks = {s for s in meaning if meaning[s]["qualification"] == "review"}
    require(marks | set(DIRECTION) | {r["step"] for r in read(PC / "coverage-addendum.json")}
            == set(FOCUS), "scope")
    corpus = read_rows(LAB / "private/corpus/r02/deduplicated.jsonl")
    selected, examples, issues, logs = matrices(meaning, edges, keyed(PC / "review.jsonl", "id"),
                                               corpus, git_chain(edges))
    links = snap.audit_links(meaning, edges, spans, selected)
    change = snap.breakpoint(edges, selected)
    require([(r["offset"], r["retained"]) for r in change] == [(0, True), (18, False)], "breakpoint")
    require([r["step"] for r in links if r["comparison"] == "reversed"] == [119, 129], "reversal")
    special = focus_checks(examples, selected, issues, edges, logs)
    verdicts = decisions(meaning, issues)
    descendants = [(s, r["ancestor"]) for s, r in meaning.items() if r["ancestor"] in FOCUS]
    probes = read_rows(LAB / "roles/probes_r02/inventory.jsonl")
    require(len(probes) == 40 and all(p["ancestor_step"] not in FOCUS for p in probes), "probe ancestry")
    pins = [LAB / "reg/continuation.md", LAB / "roles/corpus/protocol.json", PC / "meaning.jsonl",
            LAB / "roles/chronology_r02/coordinates.jsonl", PC / "transitions.jsonl",
            PC / "review.jsonl", PC / "extra-spans.jsonl", PC / "task-ledger.jsonl",
            PC / "coverage-addendum.json", LAB / "roles/bridge_r02/ACTIVE",
            LAB / "roles/probes_r02/inventory.jsonl", LAB / "private/corpus/r02/deduplicated.jsonl",
            OWN / "openings.json", OWN / "closures.json", OWN / "source-notes.tsv", HERE / "ledger.tsv"]
    result = dict(anchors={p.relative_to(LAB).as_posix(): digest(p.read_bytes()) for p in pins},
                  links=links, transition=change, focus=logs, special=special,
                  descendants=descendants, verdicts=verdicts)
    report = dict(steps=len(selected), history=6409, issues=len(logs), direction=len(DIRECTION),
                  PR_dates=sum(bool(r["pr_gap"]) for r in logs.values()),
                  Git_lower_gap=min(r["git_gap"] for r in logs.values()),
                  PR_lower_gap=min(r["pr_gap"] for r in logs.values() if r["pr_gap"]),
                  reviewed_regressions=sum(r["count"] for r in logs.values()),
                  joint=sum(len(r["joint"]) for r in logs.values()),
                  conclusions=Counter(r["verdict"] for r in verdicts.values()),
                  links=len(links), support=Counter(r["comparison"] for r in links),
                  dependent_steps=len(descendants), counts=Counter(r["stratum"] for r in meaning.values()),
                  probes=len(probes), replayed=False, eligible=False, evidence=digest(encode(result)))
    return result, report


def lock(path, raw, freeze):
    if freeze and not path.exists():
        with path.open("xb") as stream:
            stream.write(raw)
    require(raw == path.read_bytes(), path.name)


def main():
    require(sys.argv[1:] in ([], ["--freeze"]), "arguments")
    freeze = bool(sys.argv[1:])
    result, report = perform()
    lock(OWN / "audit.json", encode(result), freeze)
    lock(HERE / "summary.json", encode(report), freeze)
    files = ("README.md", "ledger.tsv", "openings.py", "snapshots.py", "summary.json", "test_checks.py", "verify.py")
    hashes = "".join(f"{digest((HERE / f).read_bytes())}  {f}\n" for f in files)
    lock(HERE / "SHA256SUMS", hashes.encode(), freeze)
    print("MATCH", encode(report).decode().strip())


if __name__ == "__main__":
    main()
