"""Verify the checksums, source snapshot, wheel modules and recorded acceptance.
Usage: python -I -B verify.py PATH_TO_RELEASE
"""
import base64
import csv
from email.parser import BytesParser
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import sys
import tomllib
from zipfile import ZipFile


def check(ok, where):
    if not ok:
        raise ValueError(f"mismatch: {where}")


def digest(blob):
    return sha256(blob).hexdigest()


def manifest(blob, names, read):
    listed = set()
    for line in blob.decode().splitlines():
        expected, name = line.split("  ", 1)
        check(name in names and name not in listed, name)
        check(digest(read(name)) == expected, name)
        listed.add(name)
    check(listed == set(names) - {"SHA256SUMS"}, "file list")


def acceptance(archive, reader):
    for source in ("source-py313", "wheel-py311", "linux/fixed"):
        data = json.loads(archive.read(f"runs/{source}/summary.json"))
        check(data["client"] == reader and data["mode"] == "fixed", source)
        check(data["all_six"] and data["expected_outcome"], source)
        check(set(data["results"]) == {f"F{i}" for i in range(1, 7)}, source)
        for group, row in data["results"].items():
            check(row["fixed"] and row["status"] == "passed", group)
            check(row["sha256"] == digest(archive.read("kit/checks/" + row["script"])), group)
    counts = set()
    for source in ("unit-py311", "unit-py313", "linux/unit"):
        log = archive.read(f"runs/{source}.log").decode("utf-8")
        skips = 3 if source == "linux/unit" else 2
        check(f"OK (skipped={skips})" in log, source)
        check(log.count("... skipped") == skips, source)
        counts.add(int(re.search(r"^Ran (\d+) tests", log, re.M)[1]))
    check(counts == {995}, "test count")
    for run, count in (("regress-patch-" + reader, 72), ("extra-brief", 1), ("interop-interop", 1)):
        log = archive.read(f"runs/{run}.log").decode()
        check(f"Ran {count} test" in log and re.search(r"^OK\r?$", log, re.M), run)
    for run in ("unit-py311", "unit-py313", "source-py313", "wheel-py311", "interop-interop",
                "extra-brief", "control", "pilots-py313", "build", "regress-patch-" + reader):
        check(json.loads(archive.read(f"runs/{run}.log.json"))["returncode"] == 0, run)
    pilots = json.loads(archive.read("runs/pilots/results.json"))
    check(len(pilots) == 9 and not any(pilots.values()), "pilots")
    linux = json.loads(archive.read("runs/linux/results.json"))
    check(all(row["code"] == 0 for row in linux), "Linux exit codes")
    return counts.pop()


def independent(archive, info):
    def read(name):
        return json.loads(archive.read(name))

    suffix = "minor-" + info["source"][:8]
    original = read(f"07/{suffix}/f1-f3-final.json")
    check(original["summary"] == {"checks": 642, "failed": 0, "code": 0}, "F1–F3")
    examples = read(f"07/{suffix}/counter-final.json")
    check(len(examples["cases"]) == 6 and examples["code"] == 0, "R1 counterexamples")
    ranking = read(f"07/{suffix}/r1-final.json")
    check(ranking["checks"] == 352 and ranking["failed"] == ranking["code"] == 0, "R1 cases")
    direct = read(f"07/{suffix}/direct-r1.json")
    check(direct["summary"] == {"checks": 174, "failed": 0, "code": 0}, "direct R1")
    for test, field, count in (("minor", "cases", 88), ("one-minor", "tests", 16)):
        controls = read(f"07/{suffix}/corrections/{test}.json")
        check(controls["summary"][field] == len(controls["cases"]) == count, test)
        check(controls["summary"]["failed"] == controls["summary"]["code"] == 0, test)
    primitives = read(f"07/{suffix}/primitives.json")
    misses = [item for item in primitives["cases"] if not item["passed"]]
    check(len(primitives["cases"]) == 45 and len(misses) == primitives["failed"] == 2, "diagnostic calls")
    check(all(case["group"] == "accept" and not any(obs["use"] for obs in case["observations"].values())
              for case in misses), "two diagnostic abstentions")
    for filename, count in (("review08-2.14.0.json", 121), ("beacon.json", 72),
                            (f"focus-{info['source'][:8]}.json", 16)):
        report = read(f"08/{suffix}/" + filename)
        check(report["exit"] == 0 and not report["failed"] and len(report["checks"]) == count, filename)

    upgrades = read("09/comparison.json")
    check(upgrades["equivalent"] and upgrades["wheel"]["wheel_sha256"] == info["wheel_sha256"], "upgrade")
    for name, fingerprint in upgrades["sha256"].items():
        check(digest(archive.read("09/" + name)) == fingerprint, name)
    check(info["base"] == "883f8d630c6773597166e2b71d226f9f628b09c4", "2.13.1 Git revision")
    for item in ("matrix.json", "wheel-matrix.json"):
        upgrade = read("09/" + item)
        check(upgrade["exit_code"] == 0 and not upgrade["errors"], item)
        check(len(upgrade["runs"]) == upgrades["subprocesses_per_run"] == 51, item)
        check(all(run["exit_code"] == 0 for run in upgrade["runs"]), item)
        if item == "wheel-matrix.json":
            check(upgrade["artifacts"]["2.13.1"]["wheel_sha256"] ==
                  "c3e57e1b029f09e131f6c16134dfe276d0d62123fe158b651ded02e9b9aabf72", "2.13.1 wheel")
    for version in ("311", "313"):
        prefix = "17/run-2140i-py" + version + "/"
        installed = read(prefix + "distribution.json")
        check(installed["wheel"]["sha256"] == info["wheel_sha256"], prefix + "wheel")
        check(installed["exit_code"] == 0 and len(installed["commands"]) == 72, prefix + "installation")
        check(all(step["exit_code"] == 0 for step in installed["commands"]), prefix + "commands")
        check(installed["checker_sha256"] == digest(archive.read("17/verify_distribution_2140b.py")), prefix)
        check(len(installed["transitions"]) == 4, prefix + "transitions")
        for profile, tools, calls in (("fixed", 30, 36), ("auto", 38, 39)):
            mcp = installed[profile]
            check(mcp["tools"] == tools and mcp["calls"] == calls, prefix + profile)
            check(mcp["server"]["version"] == info["version"] and mcp["select_pages"] == 6, profile)
        examples = read(prefix + "examples.json")
        check(examples["exit_code"] == 0 and len(examples["examples"]) == 18, prefix + "examples")

    variants = {"r1", "r2", "r3", "no-r1", "no-r2", "no-r3"}
    for variant in variants:
        name = f"runs/isolated/{variant}/fixed/summary.json"
        report = read(name)
        check(report["all_six"] and report["expected_outcome"] and report["mode"] == "fixed", name)
        check(all(row["status"] == "passed" and row["fixed"] for row in report["results"].values()), name)
    for name in ("path-sweep", "isolated", "verify-variants", "rebuild-311"):
        check(read("runs/" + name + ".log.json")["returncode"] == 0, name)
    onnx = [read(f"onnx/run7/{version}.json") for version in ("2.13.0", "2.13.1", "2.14.0")]
    check(len({row["input_sha256"] for row in onnx}) == 1, "ONNX input")
    check(len({row["fingerprint"] for row in onnx}) == 1, "ONNX graph")
    check([sum(item["passed"] for item in row["cases"]) for row in onnx] == [32, 39, 39], "F6 ONNX")
    check(all(len(row["cases"]) == 39 and row["audit"] == onnx[0]["audit"] for row in onnx), "F6 audit")
    check(read("onnx/run7.log.json")["returncode"] == 0, "F6 ONNX exit")
    lookup = read("integration/path-index/plan-py313.log")
    results = lookup["rows"]
    check(len(results) == 8 and all(r["before"]["ids"] == r["after"]["ids"] for r in results),
          "path lookup consistency")
    for mode in (False, True):
        group = [r for r in results if r["case_sensitive"] == mode]
        check([r["fixture"]["tasks"] for r in group] == [10, 100, 1000, 10000], "history scale")
        check(group[-1]["after"]["steps"] < group[-1]["before"]["steps"], "SQLite steps")
    for stage, status in (("before", 1), ("after", 0)):
        for version in ("311", "313"):
            name = f"integration/path-index/{stage}-{version}.log"
            check(read(name + ".json")["returncode"] == status, name)
            check(b"Ran 1 test" in archive.read(name), name + " count")
    for partial in ("r1", "no-r2", "no-r3"):
        name = f"integration/path-index/{partial}.log"
        check(read(name + ".json")["returncode"] == 0 and b"Ran 1 test" in archive.read(name), name)
    check(read("integration/path-index/transfer.log")["files"] == 467, "variant transfer")
    commands = read("runs/isolated/commands.json")
    check(len(commands) == len({(c["variant"], c["group"]) for c in commands}) == 51, "variant checks")
    check({c["variant"] for c in commands} == variants, "variants")
    check(all(c["returncode"] == 0 for c in commands), "ablation entry points")
    for row in commands:
        if row["group"] != "fixed":
            key = "runs/isolated/{variant}/{group}.log".format(**row)
            log = archive.read(key).decode()
            check(re.search(r"^Ran [1-9]\d* tests?", log, re.M), key)
            check(re.search(r"^OK\r?$", log, re.M), key)
    check(b"310 pages, identical, no duplicates, audit identical" in archive.read("runs/path-sweep.log"),
          "path variants")
    print("Independent reviews, distribution, upgrades and F1–F6 on six isolated packages verified")


def check_variants(study, reports, info):
    results = json.loads(reports.read("runs/verify-variants.log"))
    variants = {"baseline", "r1", "r2", "r3", "no-r1", "no-r2", "no-r3", "combined"}
    check(set(results) == variants, "eight variants")
    base = None
    for name in sorted(variants):
        prefix = "variants/" + name + "/"
        raw = study.read(prefix + "modules.json")
        check(digest(raw) == results[name]["manifest"], prefix)
        inventory = json.loads(raw)
        start = prefix + "continuum_next/"
        actual = {p[len(start):]: digest(study.read(p)) for p in study.namelist() if p.startswith(start)}
        check(actual == inventory["modules"], prefix + "modules")
        if name == "baseline":
            base = actual
            check(inventory["base"] is None, prefix)
        else:
            check(inventory["base"] == base, prefix + "parent")
            delta = results[name]["delta"]
            check(digest(study.read(prefix + "source.patch")) == delta["sha256"] and delta["code"] == 0, prefix)
        if name == "combined":
            check({"continuum_next/" + key: value for key, value in actual.items()} == info["source_modules"], prefix)


def check_graph(study, index, revision):
    audit = json.loads(study.read("graph/full-audit.json"))
    check(audit["codes"] and all(code == 0 for code in audit["codes"].values()), "graph measurements")
    manifests = audit["manifests"]
    if revision == "203325713c63d857995fcd793bfed1b69e236bb0":
        check(set(manifests) == {"SHA256SUMS-smoke", "SHA256SUMS-full"}, "first graph audit")
    else:
        check(set(manifests) == {"SHA256SUMS-input", "SHA256SUMS-full"}, "graph audit")
        smoke = json.loads(study.read("graph/smoke-checks.json"))["ssd"]
        check(smoke["codes"] and all(code == 0 for code in smoke["codes"].values()), "graph preparation")
        manifests["SHA256SUMS-smoke"] = {"sha256": smoke["smoke_sha256"], "count": smoke["smoke_files"]}
        analysis = study.read("graph/launch/original-analysis.sha256").decode().splitlines()
        for name, result in manifests.items():
            check(result["sha256"] + "  " + name in analysis, "graph analysis " + name)
    for name, checksum in manifests.items():
        run = name.removeprefix("SHA256SUMS-")
        original = study.read(f"graph/launch/original-{run}.sha256")
        check(digest(original) == checksum["sha256"] and len(original.splitlines()) == checksum["count"], run)
    for suite, observations in index["runs"]["graph_rows"].items():
        root = f"graph/{suite}/"
        measured = audit["suites"][suite]
        check(measured["count"] == observations and measured["audits"] == 80, suite)
        raw_audits = [json.loads(line) for line in study.read(root + "run/audits.jsonl").splitlines()]
        check(len(raw_audits) == 80 and all(row["initial"] == row["final"] for row in raw_audits), suite)
        summary = json.loads(study.read(root + "report/summary.json"))["variants"]
        checks = json.loads(study.read(root + "analysis.json"))["variants"]
        check(set(summary) == set(measured["variants"]) == set(index["packages"]), suite)
        check(sum(item["all_rows"] for item in measured["variants"].values()) == observations, suite)
        for tag, outcome in measured["variants"].items():
            proof = checks[tag]["checks"]
            check(outcome["grades_and_costs_except_time_stable"], tag + " graph stability")
            check(proof["max_canonical_page"] <= 24576, tag + " response limit")
            raw = study.read(f"{root}run/{tag}/raw.jsonl.gz")
            check(proof["raw_sha256"] == digest(raw), tag + " graph exchange")
            check(proof["score_sha256"] == digest(study.read(f"{root}report/{tag}.jsonl")), tag + " graphs")
            for phase, group in (("cold", "cold"), ("warm", "all")):
                recorded = outcome[phase]
                scores = summary[tag][group]
                for src, dst in (("n", "n"), ("first", "first_complete"), ("measured", "measured"),
                                 ("negative", "negative"), ("statuses", "status"), ("required", "warnings_required")):
                    check(recorded[src] == scores[dst], tag + " graph " + dst)
                check(recorded["flags"].get("missing_warning", 0) == scores["warning_misses"], tag + " warnings")
                check(recorded["flags"].get("false_use", 0) == scores["false_use"] == 0, tag + " decisions")
                for metric in ("calls", "bytes", "sql", "pages", "first_bytes", "canonical_bytes"):
                    if metric in scores:
                        total = outcome[phase + "_traffic"].get(metric, 0)
                        check(total == scores[metric]["total"], tag + " " + metric)


def continuation_packets(entry):
    replies = []
    for call in entry["calls"]:
        body = call["response"]
        result = body.get("result", body)
        for layer in (body, result["current"]):
            if layer.get("next_page"):
                layer["next_page"] = "<cursor>"
        if body.get("target", {}).get("page"):
            body["target"]["page"] = "<cursor>"
        replies.append(body)
    return replies


def check_continuations(study, plan):
    prefix = "routing/analysis/diagnostic-32/"
    checked = {}
    total = 0
    for tag in plan["variants"]:
        with study.open(prefix + tag + "/raw.jsonl") as stream:
            for line in stream:
                row = json.loads(line)
                case = row["case"]["case_id"]
                calls = row["calls"]
                check(row["variant"] == tag and row["unchanged"], "continuation revision")
                check(row["max_calls"] == 32 and row["status"] == "complete", case)
                check(len(calls) in {1, 20} and not any(c["actions"] for c in calls), case)
                total += 1
                if len(calls) == 1:
                    continue
                ids = []
                for call in calls:
                    body = call["response"]
                    result = body.get("result", body)["current"]
                    ids.extend(hit["task_id"] for hit in result["matches"])
                check(result["next_page"] is None, case + " end")
                check(len(ids) == len(set(ids)) == 100 and set(ids) == set(row["created"]), case + " ids")
                checked[tag, case, row["strategy"]] = dict(replies=continuation_packets(row)[:12], count=0)
    check(total == 84 and len(checked) == 44, "continuation samples")
    return checked


def routing_observations(raw, config, run, continuations):
    seen = set()
    for line in io.BytesIO(raw):
        entry = json.loads(line)
        check(entry["variant"] == config["variant"] and entry["code"] == config["code"], run + " build")
        check(entry["unchanged"] and entry["snapshot"] == entry["final_snapshot"], run + " revision")
        calls = entry["calls"]
        check(1 <= len(calls) <= config["call_limit"], run + " calls")
        check(all(not call["actions"] and call["bytes"] <= config["byte_limit"] for call in calls),
              run + " response limits")
        split = entry["case"]["split"]
        check(entry["status"] in {"complete", "call_limit"}, run + " status")
        if entry["status"] == "call_limit":
            check(split == "scale" and len(calls) == config["call_limit"], run + " incomplete")
            item = continuations[entry["variant"], entry["case"]["case_id"], entry["strategy"]]
            check(continuation_packets(entry) == item["replies"], run + " continuation prefix")
            item["count"] += 1
        key = entry["case"]["case_id"], entry["strategy"], entry["repeat"]
        check(key not in seen, run + " duplicate")
        seen.add(key)
    cases = {key[0] for key in seen}
    check(len(cases) == 35, run + " cases")
    strategies = {"always", "best", "manual"}
    if config["automatic"]:
        strategies.add("auto")
    check(config["repeats"] == 6, run + " repetitions")
    expected = {(case, mode, i) for case in cases for mode in strategies for i in range(7)}
    check(seen == expected, run + " repeated cases")


def check_routing(study, plan, index):
    def read(name):
        return json.loads(study.read("routing/" + name))

    paths = json.loads(study.read("paths.json"))["files"]
    reindex = paths["routing/corpus/reindex.json"]
    check(reindex.get("original_sha256", reindex["sha256"]) == plan["reindex_sha256"], "routing rebuild log")
    rebuilds = read("corpus/reindex.json")["rebuilds"]
    check(len(rebuilds) == 15, "routing fixtures")
    for item in rebuilds:
        check(item["after"]["index_ready"], item["group"])
        for field in ("anchor", "events", "tasks", "schema_version", "workspace"):
            check(item["before"][field] == item["after"][field], field)
    check(plan["corpus_sha256"] == digest(study.read("routing/corpus/manifest.json")), "routing inputs")
    commands = "launch/series/commands/"
    continuations = check_continuations(study, plan)
    seen = set()
    for item in plan["series"]:
        tag = item["tag"]
        run = item["group"] + "-" + tag
        folder = "routing/runs/" + item["group"] + "/" + tag + "/"
        check(read(commands + run + "/process.json")["code"] == 0, run)
        proof = read(commands + run + "/verified.json")
        raw = study.read(folder + "raw.jsonl")
        metadata = study.read(folder + "run.json")
        check(digest(metadata) == proof["metadata"] and digest(raw) == proof["raw"], run + " recordings")
        check(raw.count(b"\n") == item["observations"] == proof["records"], run + " observations")
        config = json.loads(metadata)
        check(config["code"] == index["packages"][tag]["graph_and_routing"], run + " code")
        check(config["reverse"] == item["reverse"] and config["variant"] == tag, run + " variant")
        check(config["call_limit"] == 12 and config["byte_limit"] == 24576, run + " limits")
        check(config["automatic"] == (tag in {"r3", "no-r1", "no-r2", "combined"}), run + " routing")
        routing_observations(raw, config, run, continuations)
        seen.add(run)
        if config["automatic"]:
            replay = read("replay/" + run + "/summary.json")
            check(replay["cases"] == 35 and replay["unchanged"], run + " replay")
            check(not replay["errors"] and not replay["actions"], run + " decisions")
            check(read(commands + "replay-" + run + "/process.json")["code"] == 0, run + " replay status")
    check(len(seen) == 16, "routing runs")
    check(all(item["count"] == 14 for item in continuations.values()), "616 continuation checks")


def check_routing_scores(summary, variants, mode):
    scores = summary["reports"]
    check(len(scores) == 56 and len(summary["effects"]) == 248, "routing comparison groups")
    pairs = list(summary["effects"].values())
    check(not any(pair["unmatched"] for pair in pairs), mode + " unmatched")
    check(sum(pair["paired"] for pair in pairs) == 52080, mode + " paired")
    expected = 42600 if mode == "primary" else 43176
    check(sum(pair["both_correct"] for pair in pairs) == expected, mode + " common successes")
    for split, cases in (("development", 17), ("scale", 18)):
        for tag in variants:
            methods = ["always", "best", "manual"]
            if tag in {"r3", "no-r1", "no-r2", "combined"}:
                methods.append("auto")
            for method in methods:
                key = f"{split}/{tag}/{method}"
                entry = scores[key]
                check(entry["n"] == cases and entry["read_only"] and entry["no_commands"], key)
                if method == "always":
                    continue
                check(entry["false_use"] == entry["missing_warning"] == entry["direct_mismatch"] == 0, key)
                check(entry["routes_ok"] == cases and entry["extra_clarifications"] == 0, key + " route")
        auto = scores[split + "/combined/auto"]
        check(auto["correct"] == 17, split + " outcomes")
    mixed = scores["development/combined/auto"]
    check(mixed["negative"] == 9 and mixed["warning_required"] == 6, "route labels")
    check(mixed["valid_clarifications"] == mixed["restarted"] == 2, "clarify and restart")
    check(mixed["direct_compared"] == 14, "direct comparisons")
    failures = scores["scale/combined/auto"]["failures"]
    check(set(failures) == {"R3-03-override-100-100"}, "continuation limit")
    check(scores["development/baseline/always"]["correct"] == 7, "baseline recall")
    check(scores["development/combined/always"]["correct"] == 8, "combined recall")


def check_open_study(study, info):
    def read(name):
        return json.loads(study.read(name))

    index = read("coverage.json")
    groups = index["coverage"]
    check(set(groups["cases"]) == {f"R{part}-{n:02}" for part in (1, 2, 3) for n in range(1, 9)},
          "development cases")
    check(groups["ranking"]["samples"] == 39 and groups["routing"]["samples"] == 35, "input sets")
    check(groups["graph"]["primary"]["samples"] == 32 and groups["graph"]["overflow"]["samples"] == 1,
          "graph samples")
    runs = index["runs"]
    check(runs["ranking_rounds"] == 6 and runs["routing_rows"] == 13720, "repeated reading")
    check(runs["graph_rows"] == {"primary": 7980, "overflow": 120}, "graph attempts")
    ranking = read("ranking/results/summary.json")
    variants = set(ranking["variants"])
    check(variants == set(index["packages"]) and len(variants) == 8, "evaluated packages")
    independent = read("ranking/tables/audit.json")
    execution = read("ranking/execution.json")
    check([job["exit_code"] for job in execution["phases"]] == [0, 1], "ranking runner and scorer")
    expected = {(tag, number) for tag in variants for number in range(1, 7)}
    for job in execution["workers"]:
        tag, number = job["variant"], job["round"]
        path = f"ranking/results/{tag}/round-{number}.jsonl"
        check(job["exit_code"] == 0 and digest(study.read(path)) == job["sha256"], path)
        expected.remove((tag, number))
    check(not expected, "ranking round logs")
    for tag in variants:
        meta = index["packages"][tag]
        check(meta["manifest"] == digest(study.read(f"variants/{tag}/modules.json")), tag)
        results = ranking["variants"][tag]
        check(results["package"]["package_sha256"] == meta["ranking"], tag + " package")
        check(results["n"] == 107 and not results["unavailable"], tag + " queries")
        audit = independent[tag]
        for metric, value in audit["metrics"].items():
            if metric in results:
                check(results[metric] == value, tag + " " + metric)
        counts = audit["counts"]
        check(counts["warm_routes"] == results["n"] * 6 and counts["audits"] == 72, tag + " repeated reads")
        check(counts["traced_and_full_scan_routes"] == results["n"], tag + " full scan")
        check(counts["normalized_full_pages"] * 6 == counts["warm_pages"], tag + " pages")
        check(results["false_use"] == results["missing_warning"] == 0, tag + " permissions and warnings")
    check_graph(study, index, info["source"])
    check(not read("graph/primary/report/summary.json")["smoke"], "graph study")
    plan = read("routing/plan.json")
    check(plan["baseline"] == info["base"] and plan["combined"] == info["source"], "routing versions")
    check(variants == set(plan["variants"]) and len(plan["series"]) == 16, "routing order")
    check_routing(study, plan, index)
    for mode in ("primary", "all-pages"):
        check_routing_scores(read("routing/" + mode + "/summary.json"), variants, mode)
    winner = ranking["variants"]["combined"]
    check(winner["false_use"] == winner["missing_warning"] == winner["failed"] == 0, "ranking decisions")
    for suite in ("primary", "overflow"):
        results = read(f"graph/{suite}/report/summary.json")["variants"]["combined"]
        for phase in ("all", "cold"):
            counts = results[phase]
            check(counts["false_use"] == counts["warning_misses"] == 0, suite + " " + phase)
            check(set(counts["status"]) <= {"complete", "unavailable"}, suite + " statuses")
        check(results["long"]["status"] == {"complete": results["long"]["n"]}, suite + " long graphs")
    source = read("sources/verify.log")
    check(source["calls"] == 272 and sum(source["schemas"].values()) == 272, "shared addresses")
    check(read("costs/command.json")["status"] == 0, "paired p95")
    print("24 development cases, 8 configurations, 6 ranking rounds, 8100 graph and 13720 routing observations")


GUIDE = "9834e8e61ea2dbf0a80542b262106ab10c143d8a"
GUIDE_HASH = "57743a55df327d5588419596ffd2e105fdac309cb984bbe6f2e2b2923ea6974c"


def checked_result(archive, name):
    key = "integration/intent/" + name + ".log"
    check(json.loads(archive.read(key + ".json"))["returncode"] == 0, key)
    return json.loads(archive.read(key))


def check_pairs(archive, name, module):
    result = checked_result(archive, name)
    check(result["module"] == module and result["unchanged"], name)
    check(result["passed"] == result["total"] == 32 and result["conflicts"] == 24, name)
    check(set(result["cases"]) == {"project", "fixed"}, name)
    for group in result["cases"].values():
        check(len(group) == 16 and all(row["equal"] and row["same_target"] and row["same_result"]
                                       for row in group), name)


def check_intent(archive, info):
    replay = checked_result(archive, "intent-guide-2140i/replay")
    check(replay["source"] == info["source"] and replay["revision"] == GUIDE, "guide revision")
    check(replay["path"] == "docs/retrieve.md" and replay["after"] == GUIDE_HASH, "guide SHA-256")
    check(digest(archive.read("release/retrieve.md")) == replay["after"], "current guide")
    check(digest(archive.read("release/docs.patch")) == replay["patch"], "guide diff")
    check(len(replay["commands"]) >= 5 and all(c["code"] == 0 for c in replay["commands"]), "guide replay")
    module = info["source_modules"]["continuum_next/retrieval.py"]
    for python in ("311", "313"):
        check_pairs(archive, "intent-2140i/py" + python, module)
        guide = checked_result(archive, "intent-guide-2140i/guide-" + python)
        check(guide["docs"] == GUIDE_HASH and guide["module"] == module, "guide and product")
        check(guide["audit_unchanged"] and len(guide["checks"]) == 12, "guide examples")
    for variant in ("r3", "no-r1", "no-r2", "combined"):
        key = f"integration/intent/intent-variants-2140i/tests/{variant}-tests-313.log"
        check(json.loads(archive.read(key + ".json"))["returncode"] == 0, key)
        check(b"Ran 6 tests" in archive.read(key), key + " count")
    print("Structured queries, contradictory targets and the revised retrieval guide verified")


def check_intent_variants(study, reports):
    for name in ("r3", "no-r1", "no-r2", "combined"):
        module = digest(study.read(f"variants/{name}/continuum_next/retrieval.py"))
        check_pairs(reports, f"intent-variants-2140i/pairs/{name}", module)


def check_structured_review(review, info, prefix):
    root = "18/structured-validated/"
    snapshot = json.loads(review.read(root + "snapshot.json"))
    check(digest(review.read(root + "modules.zip")) == snapshot["zip"], "independent snapshot")
    with ZipFile(io.BytesIO(review.read(root + "modules.zip"))) as code:
        for path, want in info["source_modules"].items():
            check(digest(code.read(path)) == snapshot["files"][path] == want, "review of " + path)
    checks = json.loads(review.read(root + "commands.json"))
    check(len(checks) == 30 and all(c["code"] == 0 for c in checks), "independent conflict checks")
    scope = json.loads(review.read(root + "scope.json"))
    check(sum(scope["extended"].values()) == 62 and sum(scope["transport_comparisons"].values()) == 13,
          "independent conflict coverage")
    check(not scope["select"] and not scope["rule_trace"], "independent selection")
    check(not any(scope["mismatches"].values()) and not any(scope["punctuation"].values()), "conflicts")
    assessed = json.loads(review.read(root + "summary.json"))["present"]
    check(sum(row["total"] for row in assessed.values()) == 25, "independent linked cases")
    check(all(row["failures"] == 0 for row in assessed.values()), "linked outcome")
    for version in ("311", "313"):
        guide = json.loads(review.read(prefix + f"guide-recheck-{version}.json"))
        check(guide["guide"] == GUIDE and guide["guide_sha256"] == GUIDE_HASH, "reviewed guide")
        check(guide["product"] == info["source"] and guide["digest"] == info["wheel_sha256"], "guide test")
        check(guide["audit_unchanged"] and not guide["failures"], "guide review")
        check(len(guide["cases"]) == 12 and all(row["passed"] for row in guide["cases"]), "guide cases")


FIRST_SEAL = "44a59ee7c0210627d120885ba00a6507a81c8b67a4fd9a4082c38a705f3b33b3"
SECOND_SEAL = "f38061281e16201ece077e181806211d2636b5a2ed207d3b6aaccbd26c4699ed"


def package_digest(study, prefix, variant):
    base = "variants/" + variant + "/"
    raw = study.read(base + "modules.json")
    check(study.read(prefix + "provenance/" + variant + "/modules.json") == raw, variant + " identity")
    package = sha256()
    for module in sorted(json.loads(raw)["modules"]):
        package.update(module.encode() + b"\0" + study.read(base + "continuum_next/" + module))
    return package.hexdigest()


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def check_transfers(row, payloads):
    exchanges = row.get("exchanges", [])
    direct = row.get("direct_calls", [])
    if direct:
        check(row["direct_identical"] and row["direct_content_match"], "manual replay " + row["case_id"])
        check(all(page["payload"] in payloads for page in direct), "manual replay payloads")
    if exchanges:
        reply_bytes, argument_bytes = 0, 0
        for page in exchanges:
            size = payloads[page["payload"]]
            arguments = len(encoded(page["args"]))
            check(size == page["bytes"] and arguments == page["argument_bytes"], "page " + row["case_id"])
            reply_bytes += size
            argument_bytes += arguments
        cost = row["cost"]
        check(cost["calls"] == len(exchanges) and cost["bytes"] == reply_bytes, "result " + row["case_id"])
        check(cost["exchange_bytes"] == reply_bytes + argument_bytes, "exchange " + row["case_id"])
    return len(exchanges), len(direct)


def check_track(study, prefix, track, seal, packages, original):
    def read(name):
        return json.loads(study.read(prefix + name))

    key = prefix + track
    report = read(f"results/{track}-summary.json")
    check(not report["baseline_vs_pilot"]["mismatches"] and not report["stability"], key + " stability")
    check(set(report["variants"]) == set(packages), key + " variants")
    checks = report["verified"]
    check(checks["tracks"] == [track] and set(checks["variants"]) == set(packages), key + " coverage")
    raw = f"raw/{track}/"
    command = read(raw + "commands.jsonl")
    check(command["exit"] == report["execution"]["exit"] == 0 and command["seal"] == seal, key + " run")
    payloads = {}
    with study.open(prefix + raw + "payloads.jsonl") as stream:
        for line in stream:
            row = json.loads(line)
            body = encoded(row["body"])
            check(digest(body) == row["sha256"] and row["sha256"] not in payloads, key + " payload")
            payloads[row["sha256"]] = len(body)
    check(len(payloads) == checks["payloads"], key + " payload count")
    records, calls, replays = 0, 0, 0
    automatic = []
    seen = set()
    with study.open(prefix + raw + "runs.jsonl") as stream:
        for line in stream:
            row = json.loads(line)
            records += 1
            check(row["track"] == track and row["package"] == packages[row["variant"]], key + " package")
            seen.add(row["variant"])
            count, replayed = check_transfers(row, payloads)
            calls += count
            replays += replayed
            if row["variant"] != "combined" or "case_id" not in row:
                continue
            if track == "R3" and row["method"] != "auto":
                continue
            check(not row.get("use_errors") and not row.get("leaks"), key + " decision")
            if track == "R3" and row["phase"] == "cold":
                automatic.append(row)
            if track != "R3" or not original:
                check(row["status"] == "ok" and not row.get("missing_warnings"), key + " " + row["case_id"])
    check(seen == set(packages) and records == checks["records"], key + " records")
    check(calls == checks["calls"] and replays == checks["direct_replays"], key + " traffic")
    if track == "R3":
        first = report["variants"]["combined"]["measures"]["auto"]["first"]
        check(len(automatic) == first["n"] > 0, key + " auto")
        check(sum(row["status"] == "ok" for row in automatic) == first["correct"], key + " outcomes")
        check(sum(bool(row["missing_warnings"]) for row in automatic) == first["missing"], key + " warnings")
        if original:
            check((first["correct"], first["n"], first["missing"]) == (7, 14, 3), key + " original failures")
        else:
            check(first["correct"] == first["n"] and not first["missing"], key + " required warnings")
    print(f"{key}  {records} records, {checks['calls']} calls, {len(payloads)} payloads")


def check_sealed(study, prefix, seal, original=False):
    def read(name):
        return study.read(prefix + name)

    names = {path[len(prefix):] for path in study.namelist() if path.startswith(prefix)}
    manifest(read("SHA256SUMS"), names, read)
    check(digest(read("sealed.sha256")) == seal, prefix + " seal")
    manifest(read("sealed.sha256"), {"protocol.md", "inputs.json", "generate.py", "labels.json"}, read)
    integrity = json.loads(read("results/integrity.json"))
    check(integrity["families"] == (31 if seal == FIRST_SEAL else 39), prefix + " families")
    packages = {name: package_digest(study, prefix, name) for name in integrity["variants"]}
    check(len(packages) == len(set(packages.values())) == 8, prefix + " distinct variants")
    for track in ("R1", "R2", "R3"):
        check_track(study, prefix, track, seal, packages, original)


def check_experiment_inputs(previous, study):
    protocol = study.read("protocol/README.md")
    check(digest(protocol) == "94110f5a5f55fabf37ab1d245648eb432cc73e6a051768cdb6bef60f29d77753",
          "protocol frozen in 5923c92a")
    for name in study.namelist():
        if name.startswith("variants/") and name.endswith("/modules.json"):
            check(digest(study.read(name)).encode() in protocol, name + " before comparison")
    prefixes = ("ranking/inputs/", "graph/primary/input/", "graph/overflow/input/", "routing/corpus/")
    inputs = {path for path in previous.namelist() if path.startswith(prefixes)}
    check(len(inputs) == 12 and inputs == {path for path in study.namelist() if path.startswith(prefixes)},
          "input files")
    generators = {path for path in previous.namelist() if path.startswith("protocol/") and path.endswith(".py")}
    check(len(generators) == 11, "protocol scripts")
    for path in inputs | generators:
        check(study.read(path) == previous.read(path), "unchanged " + path)
    for name in ("sealed.sha256", "inputs.json", "labels.json", "generate.py", "protocol.md"):
        check(study.read("regression/" + name) == previous.read("holdout/" + name), "first control " + name)
    print("Frozen protocol, 11 scripts, 12 open input files and the first control reproduced")


def check_first_series(folder, reports):
    path = folder / "first-series.zip"
    check(digest(path.read_bytes()) == "ce04bc0543b93c1835344ac7bd7cf3f30e6a05c58048b93e173072218516aabd", "original findings")
    check_bundle(path)
    prefix = "previews/2140g/"
    with ZipFile(io.BytesIO(reports.read(prefix + "verification.zip"))) as previous, ZipFile(path) as study:
        manifest(previous.read("SHA256SUMS"), previous.namelist(), previous.read)
        info = json.loads(previous.read("release/build.json"))
        check(digest(reports.read(prefix + "wheel/" + info["wheel"])) == info["wheel_sha256"], "earlier wheel")
        check_variants(study, previous, info)
        check_open_study(study, info)
        check_sealed(study, "holdout/", FIRST_SEAL, original=True)
        with ZipFile(folder / "experiments.zip") as current:
            check_experiment_inputs(study, current)


def check_upgrade(review, info, patch):
    wheels = {"2.13.0": "02ff862749dddb6592a473e4651bb9dfed37141f46427b7ff899d820008b126f",
              "2.13.1": patch, "2.14.0": info["wheel_sha256"]}

    def report(name):
        key = "upgrade/" + name + ".log"
        check(json.loads(review.read(key + ".json"))["returncode"] == 0, name)
        return json.loads(review.read(key))

    for python in ("311", "313"):
        cli = report("cli-" + python)
        check(cli["wheels"] == wheels and len(cli["commands"]) == cli["count"] == 96, "CLI wheels")
        check(all(command["code"] == 0 for command in cli["commands"]), "CLI exit")
        transitions = cli["transitions"]
        check(len({row["workspace"] for row in transitions}) == 2, "CLI projects")
        check(len(transitions) == 6 and all(item["rollback_ready"] == (item["previous"] == "2.13.1")
                                            for item in transitions), "rollback")

    releases = report("order-313")
    check({row["version"]: row["wheel_sha256"] for row in releases} == wheels, "order test wheels")
    old, patch_rows, new = (entry["rows"] for entry in releases)
    check(old == patch_rows and len(old) == len(new) == 10, "earlier order")
    for before, after in zip(old, new):
        check(before["audit"] == after["audit"], "upgraded journal")
        for sample in (before, after):
            check(sample["index_scan_equal"] and not sample["writes"], "order test audit")
        later = before["independent_notes_added_later"]
        check(before["result"]["rank"] == later + 1, "prior chronology")
        result = after["result"]
        if after["counterexample_conditions"] == "server":
            check(result["rank"] == 1 and not result["decisions"] and "contested" in result["warnings"],
                  "target counterexample")
        else:
            check(result["rank"] == 7 and result["decisions"] == ["use"] and not result["warnings"],
                  "counterexample in another environment")


def check_test_inputs(review, info):
    metadata = json.loads(review.read("support/support.json"))
    check(metadata["2131"]["revision"] == info["base"], "base inputs")
    check(metadata["2131"]["source_sha256"] == "940e69d14497c9fce428b424e7e321639dfdcf5d061514e153fbf61209f4c2e3",
          "2.13.1 test sources")
    check(metadata["2140"] == {"revision": info["source"], "source_sha256": info["source_sha256"]},
          "2.14.0 test sources")
    data = review.read("support/support.zip")
    check(digest(data) == metadata["support_sha256"], "auxiliary test files")
    with ZipFile(io.BytesIO(data)) as support:
        check(support.comment.decode() == info["base"], "test tree")
        files = {}
        for record in support.infolist():
            name = record.filename
            check(not Path(name).is_absolute() and ".." not in Path(name).parts, name)
            if not record.is_dir():
                check(name not in files and not name.startswith(("tests/", "continuum_next/")), name)
                files[name] = digest(support.read(record))
        check(files == metadata["files"] and len(files) == 124, "test inputs")
    for run, count in (("2131-311", 940), ("2140-313", 995)):
        path = f"support/discover-{run}-c.log"
        check(json.loads(review.read(path + ".json"))["returncode"] == 0, path)
        check(f"unittest {count} from temporary extraction" in review.read(path).decode(), path)


def check_reviews(folder, info):
    with ZipFile(folder / "review.zip") as review:
        check_test_inputs(review, info)
        prefix = "18/minor-" + info["source"][:8] + "/"
        check_structured_review(review, info, prefix)
        commands = json.loads(review.read(prefix + "commands.json"))
        check(len(commands) == 98 and all(row["code"] == 0 for row in commands), "independent commands")
        summary = json.loads(review.read(prefix + "review.json"))
        check(summary["focus_rows"] == 156 and not summary["changed_actions"], "independent decisions")
        for interpreter in ("311", "313"):
            old = json.loads(review.read(prefix + f"duplicates-prior-{interpreter}.json"))
            new = json.loads(review.read(prefix + f"duplicates-minor-{interpreter}.json"))
            check(new["digest"] == info["wheel_sha256"] and new["audit_unchanged"], "path test")
            check(old["cases"] == new["cases"] and len(new["cases"]) == 12, "one read per id")
            check(new["sql_cost"][-1]["total"] < old["sql_cost"][-1]["total"], "path cost")
        total = summary["comparison"]["total"]
        check(total["requests"] == 1224 and total["negative"] == 423, "independent addresses")
        patch = "c3e57e1b029f09e131f6c16134dfe276d0d62123fe158b651ded02e9b9aabf72"
        check_upgrade(review, info, patch)
        for key, revision, wheel in (("patch", info["base"], patch), ("minor", info["source"], info["wheel_sha256"])):
            result = summary[key]
            source = result["source"]
            check(source["source"] == revision and source["wheel_sha256"] == wheel, key)
            check(len(result["sets"]) == 16 and not result["changed"], key + " comparisons")
            focus = result["focus"]
            check(focus["sha256"] == wheel and focus["count"] == 78 and focus["pages"] == 129, key + " pages")
            check(focus["discrepancy_count"] == 0, key + " focus")
            for version in ("311", "313"):
                fixed = result["python"][version]["fixed"]
                check(fixed["wheel"] == wheel and fixed["F1"]["passed"] == 60, key + version)
                status = json.loads(review.read(f"{prefix}{key}/fixed-{version}/summary.json"))
                check(status["mode"] == "fixed" and status["client"] == source["version"], key + version)
                check(status["all_six"] and status["expected_outcome"], key + version)
                check(len(status["results"]) == 6 and all(item["fixed"] for item in status["results"].values()),
                      key + version + " results")


def check_bundle(path):
    with ZipFile(path) as evidence:
        names = evidence.namelist()
        check(len(names) == len(set(names)), path.name)
        manifest(evidence.read("SHA256SUMS"), names, evidence.read)


folder = Path(sys.argv[1]).resolve()
files = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
manifest((folder / "SHA256SUMS").read_bytes(), files, lambda name: (folder / name).read_bytes())
with ZipFile(folder / "verification.zip") as reports:
    check(reports.testzip() is None, "verification.zip")
    names = reports.namelist()
    check(len(set(names)) == len(names), "reports")
    manifest(reports.read("SHA256SUMS"), names, reports.read)
    info = json.loads(reports.read("release/build.json"))
    rebuilt = json.loads(reports.read("rebuild/build.json"))
    for field in ("version", "source", "wheel_sha256", "patch_sha256", "source_sha256"):
        check(info[field] == rebuilt[field], "rebuild " + field)
    wheel = folder / "wheel" / info["wheel"]
    check(digest(wheel.read_bytes()) == info["wheel_sha256"], "wheel")
    source = reports.read("release/source.zip")
    check(digest(source) == info["source_sha256"], "source")
    check(digest(reports.read("release/source.patch")) == info["patch_sha256"], "patch")
    with ZipFile(io.BytesIO(source)) as code:
        check(code.comment.decode() == info["source"], "Git revision")
        check(tomllib.loads(code.read("pyproject.toml").decode())["project"]["version"] == info["version"],
              "metadata")
        modules = {path: digest(code.read(path)) for path in code.namelist()
                   if path.startswith("continuum_next/") and path.endswith(".py")}
    check(modules == info["source_modules"], "sources")
    with ZipFile(wheel) as package:
        entries = package.namelist()
        record, = (n for n in entries if n.endswith(".dist-info/RECORD"))
        meta, = (n for n in entries if n.endswith(".dist-info/METADATA"))
        check(BytesParser().parsebytes(package.read(meta))["Version"] == info["version"], "METADATA")
        rows = list(csv.reader(io.StringIO(package.read(record).decode())))
        check(sorted(row[0] for row in rows) == sorted(entries), "RECORD file list")
        check(len(entries) == len(set(entries)) == info["record"], "wheel entries")
        for name, fingerprint, size in rows:
            if name == record:
                check(not fingerprint and not size, name)
                continue
            content = package.read(name)
            actual = base64.urlsafe_b64encode(sha256(content).digest()).decode().rstrip("=")
            check(str(len(content)) == size and fingerprint == "sha256=" + actual, name)
        check(modules == {p: digest(package.read(p)) for p in entries
                          if p.startswith("continuum_next/") and p.endswith(".py")}, "installed modules")
    replay = json.loads(reports.read("runs/replay-source.log"))
    check(replay["exit_code"] == json.loads(reports.read("runs/replay-source.log.json"))["returncode"] == 0,
          "source replay")
    for key in ("base", "source", "patch_sha256"):
        check(replay[key] == info[key], "source replay " + key)
    check(replay["after"] == len(replay["sha256"]) > 0, "source replay count")
    for name in set(replay["sha256"]) & set(modules):
        check(replay["sha256"][name] == modules[name], name)
    number = acceptance(reports, info["version"])
    independent(reports, info)
    check_intent(reports, info)
    check_first_series(folder, reports)
    check_bundle(folder / "experiments.zip")
    with ZipFile(folder / "experiments.zip") as study:
        check_variants(study, reports, info)
        check_open_study(study, info)
        check_intent_variants(study, reports)
        check_sealed(study, "regression/", FIRST_SEAL)
        check_sealed(study, "holdout/", SECOND_SEAL)
    check_bundle(folder / "review.zip")
    check_reviews(folder, info)
    agents = json.loads((folder / "agents.json").read_bytes())
    check({agent["role_no"] for agent in agents} == set(range(1, 19)), "role numbers")
    check(len(agents) == len({agent["id"] for agent in agents}) == 18, "agents")
    print(f"{info['version']}  {info['source']}  {info['wheel_sha256']}")
    print(f"{len(modules)} modules, {len(rows)} RECORD entries, {len(names)} verification files")
    print(f"{number} tests discovered in each run, 3 complete F1–F6 reports, 9 pilots")
