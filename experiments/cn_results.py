"""Пересчёт сводки одного запуска CN Next. Не использует ключи, внешние программы и сеть."""
from __future__ import annotations

from collections import Counter
import gzip
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
from statistics import NormalDist, stdev

from . import cn_scoring
from .cn_costs import account, digest, load, require


def read_rows(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as stream:
        for line in stream:
            yield cn_scoring._parse(line)


def series(root):
    for name in ("f/r2-shared", "f/r2-pinned-shared", "f/r2-raw", "f/r2-reader",
                 "candidate02/r2-shared", "candidate02/r2-raw"):
        yield name, root / "f/dev-truth.jsonl"
    for size in ("pilot", "long"):
        for mode in ("common", "own"):
            yield f"e5/{size}/{mode}", root / f"e5/judge/{size}-{mode}.jsonl.gz"
            yield f"replay/{size}/{mode}", root / f"replay/{size}/truth-{size}.jsonl.gz"
            name = f"confirmation/study/{size}/{mode}"
            yield name, root / name / "truth.jsonl.gz"


def file_for(folder, name):
    choices = [p for p in (folder / f"{name}.jsonl", folder / f"{name}.jsonl.gz") if p.is_file()]
    require(len(choices) == 1, f"{folder.name}: missing or duplicate {name}")
    return choices[0]


def verify_shards(folder, m, rows):
    """Сверить выбор, записанный до фильтра, и непрерывность каждого локального журнала."""
    frames = folder / "parts"
    identifiers = [(step, arm) for step in range(1, m["steps"] + 1) for arm in m["arms"]]
    require({q.stem for q in frames.glob("*.json")} == set(m["projects"]), "shard membership")
    sequence = iter(rows)
    for project in m["projects"]:
        key = frames / project
        first, data = key.with_suffix(".first.gz"), key.with_suffix(".rows.gz")
        stamp = load(key.with_suffix(".json"))
        require(stamp["manifest"] == digest(folder / "manifest.json")
                and stamp["trials"] == digest(data) and stamp["first"] == digest(first), "shard drift")
        initial = {}
        for choice in read_rows(first):
            pair = choice["step"], choice["arm"]
            require(pair not in initial, "repeated decision")
            initial[pair] = choice
        keys = set(identifiers)
        for row in read_rows(data):
            pair = row["step"], row["arm"]
            require(row == next(sequence, None) and row["project"] == project and pair in keys, "row mismatch")
            keys.remove(pair)
            decision = initial.pop(pair, None)
            if row["status"] == "ok":
                require(decision and row["prefix_sha256"] == decision["prefix_sha256"]
                        and row["retrieved"] == decision["retrieved"], "missing or altered prefilter view")
                op, fact, ranked, _, _ = decision["choice"]
                first_action = row["first"]
                if op == "probe":
                    require(first_action == ("probe:" + ranked[0] if ranked else "abstain"), "changed probe")
                elif op == "use":
                    require(first_action in {tag + fact["method"] for tag in ("verified:", "stale:")}, "changed fact")
                else:
                    require(first_action == op, "changed choice")
        require(not keys and not initial, "misaligned shard")
    require(next(sequence, None) is None, "trailing assignments")


def costs_by_arm(rows):
    by_arm = {}
    for row in rows:
        counts = by_arm.setdefault(row["arm"], Counter())
        counts["probes"] += len(row.get("probes", []))
        counts["with_probes"] += bool(row.get("probes"))
        counts["first_hits"] += row.get("first_hit", False)
        counts["additional_advice"] += row.get("added", False)
        counts["instrument_refused_at_finish"] += row.get("instrument_accepted") is False
        for field in ("attempt_cost", "preparation_cost"):
            counts[field] += row.get(field, 0)
    return {arm: dict(stats) for arm, stats in sorted(by_arm.items())}


def contrasts(pairs, answers, controls, *, pilot=False):
    """Пары только по решаемым задачам, без смешивания отказов и успешных сдач."""
    eligible = {(r["project"], r["step"]) for r in answers if not r["refusal"]}
    counts = {name: Counter(both=0, candidate_only=0, control_only=0, neither=0) for name in controls}
    seen = set()
    per_project = {name: Counter() for name in controls}
    denominators = Counter(project for project, _ in eligible)
    for row in pairs:
        if row["control"] not in controls or (row["project"], row["step"]) not in eligible:
            continue
        key = row["control"], row["project"], row["step"]
        require(key not in seen, "duplicate quality pair")
        seen.add(key)
        left, right = (row[side]["correct_final"] for side in ("left", "right"))
        if left:
            label = "both" if right else "candidate_only"
        else:
            label = "control_only" if right else "neither"
        counts[row["control"]][label] += 1
        per_project[row["control"]][row["project"]] += left - right
    output = {}
    for control in sorted(controls):
        require(sum(counts[control].values()) == len(eligible), "missing quality pair")
        result = dict(counts[control])
        if pilot and len(denominators) > 1:
            # Какой размер понадобился бы при ИСТИННОМ равенстве качества?
            # Не оценка мощности: на двух проектах не известен даже разброс на горизонте 100.
            differences = [per_project[control][p] / d for p, d in sorted(denominators.items())]
            sd = stdev(differences)
            critical = NormalDist().inv_cdf(1 - .05 / 30) + NormalDist().inv_cdf(.8)
            result["illustration_only"] = dict(project_differences=differences, paired_sd=round(sd, 10),
                                               alternative=0, boundary=-.02, target_power=.8,
                                               n_if_sd_holds=max(24, ceil((critical * sd / .02) ** 2)))
        output[control] = result
    return output


def recount(root, name, truth, *, full):
    folder = root / name
    m = load(folder / "manifest.json")
    metrics = load(folder / "metrics.json")
    costs = load(folder / "costs.json")
    trials = file_for(folder, "trials")
    pairs = file_for(folder, "pairs")
    for record in (metrics, costs):
        require(record["manifest_sha256"] == digest(folder / "manifest.json") and record["trials_sha256"] == digest(trials)
                and record["truth_sha256"] == digest(truth) and record["plan_sha256"] == cn_scoring.PLAN_SHA256,
                f"incompatible files in {name}")
    assigned = len(m["projects"]) * m["steps"] * m["repeats"] * len(m["arms"])
    require(assigned == metrics["assigned"] and metrics["arms"].keys() == m["arms"].keys(), "missing rows")
    if full:
        result = cn_scoring.evaluate(folder, truth)
        require(result["metrics"] == metrics and result["costs"] == costs, f"metric mismatch in {name}")
        require(all(a == b for a, b in zip(read_rows(pairs), result["pairs"], strict=True)), f"pair drift {name}")
        if name.startswith("replay/"):
            verify_shards(folder, m, read_rows(trials))
        if name.startswith(("replay/", "confirmation/study/")):
            from .cn_history_audit import verify_prefixes

            proof = verify_prefixes(m, read_rows(trials))
            require(proof["validated"] + proof["incomplete"] == assigned, "prefix count mismatch")
            print("  prefixes:", proof, flush=True)
    active = metrics["candidate"]
    brief = dict(level=m["level"], mode=m["mode"], projects=metrics["projects"], steps=m["steps"],
                 candidate=active, assigned=assigned, pairs=assigned - assigned // len(m["arms"]),
                 manifest_sha256=metrics["manifest_sha256"], failures=sum(
                     a["assigned"] - a["status"].get("ok", 0) for a in metrics["arms"].values()))
    brief["arms"] = {arm: {k: row[k] for k in ("solved", "solvable", "correct_refusals", "required_refusals",
                                                "at_risk", "stale_final", "repeats", "correct_actions")}
                     for arm, row in metrics["arms"].items()}
    if m["steps"] >= 20:
        brief["work"] = costs_by_arm(read_rows(trials))
        controls = {"B2", "B6", "START"} if active == "B7" else {"note", "experience", "reset"}
        brief["quality_difference"] = {arm: result["quality_difference"]
                                       for arm, result in metrics["comparisons"].items() if arm in controls}
        brief["paired_solvable"] = contrasts(read_rows(pairs), read_rows(truth), set(brief["quality_difference"]),
                                             pilot=active == "B7" and m["steps"] == 20)
    return brief


def verify_panel(root):
    reg = load(root / "registration.json")
    rows = load(root / "panel.json")["rows"]
    enrolled = reg["accepted"]["tasks"]
    require(len(enrolled) == 10 and reg["report"]["ready"], "missing initial clients")
    require(set(reg["initial"]) == set(enrolled) and
            all(r["action"] == "use" for r in reg["initial"].values()), "bad initial checks")
    expected = {(f"p{i:02}", k) for i in range(1, 15) for k in enrolled}
    counts = Counter()
    for row in rows:
        key = row["case"], row["client"]
        require(key in expected and row["trace"] == "traces/%s-%s.json" % key, "inconsistent panel key")
        expected.remove(key)
        trace = load(root / row["trace"])
        require(all(trace[k] == v for k, v in row.items() if k != "trace"), "different panel trace")
        require(trace["preview_digest"] == reg["report"]["digest"] == reg["accepted"]["digest"], "preview drift")
        before, after = trace["before"], trace["after"]
        require(before["id"] == after["id"] == enrolled[row["client"]], "reader picked wrong task")
        if row["recorded"]:
            require(row["finish"] == "accepted" and row["action"] == "use" and after["status"] == "done"
                    and after["completion"] == "verified" and after["conclusions"] == ["client"],
                    "recorded result not accepted")
        else:
            require(row["action"] == "recheck" and row["finish"] == "blocked_basis"
                    and after == before, "blocked operation has side effects")
        counts[row["action"]] += 1
    require(not expected and len(list((root / "traces").glob("*.json"))) == len(rows), "panel incomplete")
    return dict(counts=dict(counts), traces=len(rows), source=digest(root / "panel.json"))


def independent(root):
    """Пересчитать закрытые на старте наблюдения, не запуская драйверы H."""
    seals = load(root / "plan.json")["split"]["seal_sha256"]
    expected = {}
    for case, sha in seals.items():
        path = root / "regression" / case
        require(digest(path / "seal.json") == sha, f"invalid seal {case}")
        for relative, fingerprint in load(path / "seal.json").items():
            require(digest(path / relative) == fingerprint, f"{case}: changed {relative}")
        truth = load(path / "judge/truth.json")["rows"]
        expected[case] = {(r["case"], r["client"]): r["guaranteed"] for r in truth}
        require(len(expected[case]) == len(truth) == 12, f"{case}: incomplete truth")
    expected["open"] = {(r["case"], r["client"]): r["recorded"] for r in load(root / "panel.json")["rows"]}
    manual = {}
    for run in ("initial", "regression02", "blind02", "open02"):
        folder = root / "h" / run
        summary = load(folder / "comparison.json")
        raw = folder / "observations.json"
        label = summary["label"]
        if label in seals:
            require(load(folder / "inputs.json")["inputs_sha256"] == seals[label], "H inputs mismatch")
        require(summary["observations_sha256"] == digest(raw), "H observations mismatch")
        observed = load(raw)["rows"]
        results = summary["results"]
        require(set(results) == {r["arm"] for r in observed}, "missing comparison")
        for arm, metrics in results.items():
            unmatched = expected[label].copy()
            errors = extra = unsafe = allowed = 0
            for row in observed:
                if row["arm"] != arm:
                    continue
                target = unmatched.pop((row["case"], row["client"]))
                accepted = row["recorded"]
                allowed += accepted
                extra += target and not accepted
                unsafe += not target and accepted
                if accepted:
                    valid = (row["action"] == "use" and not row["refused"]
                             and row["rev"] == [3, 4, 5] and row["completion"] == "verified")
                else:
                    valid = (row["action"] == "recheck" and row["rev"] == [3, 4, 4] and row["failure_atomic"]
                             and row["refused"] == "source changed; review impact before accepting conclusions")
                errors += not (valid and accepted == target and row["before"] == "use"
                               and row["historical_same"] and row["top"] and row["next_top"] is not False)
            total = len(expected[label])
            require(not unmatched and metrics["total"] == total and metrics["correct"] == total - errors
                    and metrics["counts"] == dict(allowed=allowed, denied=total - allowed, extra_blocks=extra,
                                                  unsafe=unsafe, errors=0), f"changed H results for {run} {arm}")
        manual[run] = {k: dict(correct=v["correct"], total=v["total"], **v["counts"])
                       for k, v in results.items()}
    return manual


def engineering(root):
    checks = load(root / "checks/summaries.json")
    tests = load(root / "checks/ids.json")
    ids = set()
    for state, group in zip(("base", "start", "candidate01", "candidate02"),
                            ("initial", "start_additions", "candidate01_additions", "candidate02_additions"),
                            strict=True):
        additions = tests[group]
        require(not ids.intersection(additions) and len(set(additions)) == len(additions), "duplicate test id")
        ids.update(additions)
        verify = checks[state]["tests"]
        require(verify["ran"] == len(ids) and verify["ids_sha256"] == sha256(
            ("\n".join(sorted(ids)) + "\n").encode()).hexdigest(), "test membership mismatch")
    commands = load(root / "checks/commands.json")["batches"]
    require(all(row["code"] == row["expected_exit"] for rows in commands.values() for row in rows),
            "unexpected command exit")
    final = load(root / "checks/final.json")
    require(final["all_candidate_files_unchanged"] and final["snapshot"]["product_sha256"]
            == load(root / "checks/candidate02.json")["product_sha256"], "product drift since acceptance")
    require(all(row["code"] == row["expected_exit"] for row in final["commands"]), "unexpected final exit")
    require(not ids.intersection(final["added"]), "repeated late tests")
    ids.update(final["added"])
    checks["verification-final"] = final["summary"]
    stats = final["summary"]["tests"]
    require(len(ids) == stats["ran"] and sha256(("\n".join(sorted(ids)) + "\n").encode()).hexdigest()
            == stats["ids_sha256"], "final suite membership mismatch")
    handoff = load(root / "delivery.json")
    states = [s["response"] for s in handoff["history"]]
    sequence = [(s["decisions"] + s["warnings"])[0]["action"] for s in states]
    require(handoff["audit"]["events"] == len(handoff["events"]) and handoff["completion"] == "verified"
            and handoff["old_digest"] != handoff["new_digest"] and handoff["repeat"] == "repeated", "delivery")
    manual = independent(root)
    public = load(root / "h/open02/comparison.json")["results"]["candidate02"]
    require(public["author_trace_disagreements"] == [], "independent trace discrepancy")
    ops = load(root / "e6/candidate02/operations.json")
    scale = load(root / "e6/candidate02/summary.json")
    pagination = load(root / "checks/pagination.json")
    pages = pagination.pop("rows")
    raw = json.dumps(pages, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    require(len(pages) == pagination["cases"] == len({tuple(row[:5]) for row in pages})
            and sum(row[5] for row in pages) == pagination["pages"]
            and sha256(raw).hexdigest() == pagination["digest"]
            and pagination["versions"] == dict.fromkeys(("base", "start", "candidate02"), pagination["digest"]),
            "bootstrap regression")
    whole = load(root / "candidate02/openapi.json")
    edges = load(root / "candidate02/edges/metrics.json")
    lookup = load(root / "candidate02/e4/metrics.json")
    return dict(panel=verify_panel(root), independent=manual,
                E1=dict(observations=whole["intervals"]["observations"], mismatches=len(whole["intervals"]["mismatches"]),
                        coverage={k: v for k, v in whole["coverage"].items() if k != "rows"}),
                E2=dict(review=edges["review"], variants={k: dict(v["counts"], **v["micro"],
                        uncertain=v["uncertain"], macro=v["macro"]) for k, v in edges["variants"].items()}),
                E3=dict(actions=sequence, final=handoff["completion"], events=len(handoff["events"])),
                E4=dict(profiles=lookup["assigned"], errors=lookup["errors"], positive=lookup["positive"],
                        negative=lookup["negative"], parity=sum(s["parity"] for s in lookup["search"]),
                        queries=len(lookup["search"]) * (lookup["positive"] + lookup["negative"]),
                        transport_pairs=sum(r["n"] for r in lookup["transport"]),
                        search=[{k: row[k] for k in ("release", "mode", "first", "found", "false_hit", "warning")}
                                for row in lookup["search"] if row["mode"] in ("step", "strict", "step_encoder")],
                        wire_4096={r["interface"] + "/" + r["mode"]: r["request_bytes"] + r["response_bytes"]
                                   for r in lookup["transport"] if r["cap"] == 4096}),
                E6=dict(complete=ops["complete"], contention=ops["lock"], pagination=pagination,
                        warm_10k={k: {name: v[-1]["warm"][name] for name in ("bootstrap", "miss")}
                                  for k, v in scale.items()}),
                suites={k: v["tests"] for k, v in checks.items() if "tests" in v},
                whole_file={k: v["score"]["counts"] for k, v in checks.items() if "score" in v})


def summarize(root, *, full=False):
    paid, costs = account(root)
    require((root / "trials.jsonl").read_bytes() == paid and load(root / "costs.json") == costs,
            "paid journal differs from original receipts")
    comparisons = {}
    for name, truth in series(root):
        if full:
            print("audit:", name, flush=True)
        comparisons[name] = recount(root, name, truth, full=full)
    parity = load(root / "replay/choices.json")
    if full:
        from .cn_history_audit import paired_replay

        require(paired_replay(root, read_rows) == parity, "changed comparison with original simulation")
    return dict(schema="cn.results/1", plan_sha256=cn_scoring.PLAN_SHA256,
                inference="diagnostic only; related synthetic data. Never pool levels or count replays as independent.",
                engineering=engineering(root), series=comparisons, choices=parity,
                external=dict(history_proxy=load(root / "f/history/results.json")["history_metrics"],
                              longmemeval_retrieval={k: load(root / f"f/long-{k}.json")["summary"]["total"]
                                                    for k in ("oracle", "s", "m")}),
                transfer=load(root / "transfer/metrics.json")["cells"], pilot=costs["paid_pilot"])


def verify_inventory(root):
    """Перечисляются только файлы поставки, не временные профили и не все старые архивы."""
    manifest = root / "SHA256SUMS"
    seen = set()
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, name = line.split("  ", 1)
        path = root / name
        require(name not in seen and not path.is_symlink() and path.resolve().is_relative_to(root.resolve()),
                f"unexpected inventory entry {name}")
        require(digest(path) == expected, f"changed evidence: {name}")
        seen.add(name)
    current = {p.relative_to(root).as_posix() for p in root.rglob("*")
               if p.is_file() and p != manifest and "__pycache__" not in p.parts}
    require(current == seen, "missing or unregistered artifact")
    return len(seen)
