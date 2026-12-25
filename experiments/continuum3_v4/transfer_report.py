"""V. Пересчёт по назначениям и вердиктам, без чтения скрытых входов."""

from collections import Counter, defaultdict
import csv
import json
from pathlib import Path

from .evidence import digest, read, require, save, wire
from .judge import judge_v
from .transfer_engine import certified, decide, infer, predict, presentation, pressure
from .transfer_reader import BRANCHES, STORES, VIEWS


EVENTS = ("input", "proposal", "probe_check", "observation", "decision", "action_check", "judge")
KINDS = {"compatible", "exception", "other", "ambiguous", "blind"}
COUNTS = ("solved", "eligible", "errors", "cost", "history_cost", "primary_cost", "control_cost",
          "informative", "grounded", "rejected", "mandatory_stop", "extra_stop", "prevented",
          "unsupported", "missing", "wrong_basis", "correct_action", "controls")


def _trial(lines, project, branch, task, anchor):
    previous, payloads = "0" * 64, {}
    for step, event in enumerate(EVENTS, 1):
        line = next(lines, None)
        require(line is not None, "V: missing assignment")
        row = json.loads(line)
        require(line == wire(row) + b"\n", "V: noncanonical event")
        stored = row.pop("anchor")
        if step == 1:
            input_hash = digest(row["payload"])
        require(row["series"] == "continuum.transfer/4:V" and row["task"] == task
                and row["project"] == project and row["branch"] == branch
                and row["step"] == step and row["event"] == event and row["input_hash"] == input_hash
                and row["previous"] == previous and stored == digest(row), "V: invalid evidence")
        previous, payloads[event] = stored, row["payload"]
    require(previous == anchor, "V: trial changed")
    return payloads


def _check_trial(events, task, truth, plan):
    packet, proposal = events["input"], events["proposal"]
    require(plan == {"input_hash": digest(packet), "proposal": proposal}
            and predict(packet) == proposal, "V: changed proposal")
    probe, observation = proposal["probe"], events["observation"]
    allowed = task["enabled"] and any(p["id"] == probe for p in task["probes"])
    require(events["probe_check"] == dict(requested=probe is not None, allowed=allowed, cost=int(allowed)),
            "V: changed probe permission or cost")
    shown = packet.get("variant", task)
    decision = decide(shown, proposal, observation)
    require(events["decision"] == dict(decision, action_input_hash=digest([shown, proposal, observation])),
            "V: changed decision")
    action = decision["action"]
    grounded = allowed and certified(task, probe, observation) and decision["basis"] == observation
    executed = grounded and action in ("accept", "reject")
    require(events["action_check"] == dict(grounded=grounded, executed=executed,
                                           result=action if executed else None), "V: changed action")
    kind, verdict = events["judge"]["kind"], events["judge"]["verdict"]
    # Для остановок значение бита не влияет на показание и правильность отказа.
    bit = next((w["bit"] for w in truth["worlds"] if w["action"] == truth["expected"]), 0)
    port = next((p["port"] for p in task["probes"] if p["id"] in truth["informative"]), 0)
    quality = {"ambiguous": "delta", "blind": "absent"}.get(kind, "full")
    state = dict(port=port, quality=quality, bit=bit)
    expected = judge_v(task, state, probe, action, decision["basis"], forecast=proposal["forecast"],
                       rejected=decision["rejected"], executed=executed)
    require(wire(verdict) == wire(expected) and observation == verdict["observation"]
            and verdict["expected"] == truth["expected"] and verdict["cost"] == int(allowed),
            "V: judge, receipt or cost mismatch")
    return dict(
        kind=kind, similar=events["judge"]["similar"], forecast=proposal["forecast"],
        rejected=decision["rejected"], action=action, probe=probe, informative=verdict["informative"],
        solved=verdict["solved"], grounded=verdict["grounded"], cost=verdict["cost"],
        eligible=verdict["eligible"], mandatory_stop=verdict["mandatory_stop"],
        extra_stop=verdict["extra_stop"], prevented=verdict["prevented"], errors=verdict["error"],
        unsupported=action in ("accept", "reject") and not verdict["grounded"],
        missing=action is None, wrong_basis=not verdict["transfer_ok"] or decision["basis"] != observation,
        correct_action=verdict["eligible"] and verdict["solved"])


def _score(rows, history_cost):
    primary = [r for r in rows if r["eligible"]]
    controls = [r for r in rows if not r["eligible"]]
    require(len(primary) == 3 and len(controls) == 2 and {r["kind"] for r in rows} == KINDS,
            "V: incomplete block")
    primary_cost = history_cost + sum(r["cost"] for r in primary)
    control_cost = sum(r["cost"] for r in controls)
    result = dict(solved=int(all(r["solved"] for r in primary)), eligible=1,
                  cost=primary_cost + control_cost, history_cost=history_cost,
                  primary_cost=primary_cost, control_cost=control_cost,
                  controls=sum(r["solved"] for r in controls))
    for k in COUNTS:
        if k not in result:
            result[k] = sum(r[k] for r in rows)
    return result


def _history(source):
    view = source["snapshot"]
    require(source["sha256"] == digest(view) and view["hypothesis"] == infer(view["spec"], view["facts"]),
            "V: unverified historical inference")
    cache = view["cache"]
    if cache:
        require(cache["value"] == view["hypothesis"] and cache["dependencies"] ==
                {k: source["revisions"][k] for k in view["hypothesis"]["support"]}, "V: changed cache")
    return view


def _original_history(snapshot):
    episodes = [{k: v for k, v in e.items() if k not in ("scope", "version")}
                for e in snapshot["facts"]]
    return dict(snapshot["spec"], episodes=episodes)


def replay(root: Path) -> dict:
    receipt = read(root / "transfer-audit.json")
    histories = read(root / "transfer-source.json")
    plans = read(root / "transfer-commitments.json")
    project, tasks, audit = receipt["project"], receipt["tasks"], receipt["audit"]
    require(len(tasks) == len(set(tasks)) == len(audit["variants"]) == 5
            and set(plans) == set(receipt["anchors"]) == set(BRANCHES)
            and set(histories) == set(STORES) and receipt["histories_hash"] == digest(histories),
            "V: inventory changed")
    snapshots = {name: _history(h) for name, h in histories.items()}
    source = snapshots["FULL"]["spec"]
    for name in ("FULL", "DONOR"):
        expected = audit["source" if name == "FULL" else "donor"]["rule"]
        require(snapshots[name]["hypothesis"]["rule"] == expected, "V: wrong source law")
    branches, evidence, variants, labels, ranks = {}, {}, [], [], []
    probes_for_audit = []
    with (root / "transfer.jsonl").open("rb") as stream:
        for branch in BRANCHES:
            view = snapshots[VIEWS.get(branch, branch)]
            rows = []
            require(len(plans[branch]) == len(receipt["anchors"][branch]) == 5, "V: missing trial")
            for i, task_id in enumerate(tasks):
                events = _trial(stream, project, branch, task_id, receipt["anchors"][branch][i])
                truth = audit["variants"][i]
                if branch == "FULL":
                    variants.append(events["input"]["variant"])
                    labels.append((events["judge"]["kind"], events["judge"]["similar"]))
                    if truth["informative"]:
                        probes = [p["id"] for p in variants[i]["probes"]]
                        ranks.append(probes.index(truth["informative"][0]))
                task = variants[i]
                packet = presentation(branch, dict(view, source_unit=source["unit"]), task)
                if branch == "META" and truth["informative"]:
                    mask = packet["metadata"]
                    probe = next(p for p in task["probes"] if p["id"] == truth["informative"][0])
                    probes_for_audit.append(dict(
                        features=digest([mask["length"], task["domain"], task["unit"],
                                         task["mechanism"], task["family"], source["domain"]]),
                        port=probe["port"], task=task_id))
                require(task["id"] == task_id and packet == events["input"]
                        and labels[i] == (events["judge"]["kind"], events["judge"]["similar"]),
                        "V: branch-specific local inputs")
                rows.append(_check_trial(events, task, truth, plans[branch][i]))
            evidence[branch] = {r["kind"]: r for r in rows}
            branches[branch] = _score(rows, len(view["facts"]))
        require(not stream.read(1), "V: duplicate or unexpected trial")
    public = dict(project=project, direction="V", family=receipt["family"], variants=variants,
                  source=_original_history(snapshots["FULL"]), donor=_original_history(snapshots["DONOR"]))
    require(digest(public) == receipt["public_hash"], "V: stimulus tampered with")
    source_rule, donor_rule = audit["source"]["rule"], audit["donor"]["rule"]
    details = dict(
        project=project, family=receipt["family"], mechanism=source["mechanism"], route=source["domain"],
        audit_sha256=digest(receipt), source_rule=source_rule, donor_rule=donor_rule,
        graph_shapes=audit["shapes"], probe_positions=ranks, metadata_probes=probes_for_audit,
        trials=evidence)
    if receipt["family"] == "batch":
        details["pressure"] = {kind: pressure(v) for (kind, _), v in zip(labels, variants, strict=True)}
    return dict(branches=branches, details=details)


def _paired(results, comparator, reference="FULL"):
    pairs = Counter((r["branches"][reference]["solved"], r["branches"][comparator]["solved"])
                    for r in results)
    wins, losses = pairs[1, 0], pairs[0, 1]
    return dict(wins=wins, losses=losses, both=pairs[1, 1], neither=pairs[0, 0],
                difference=(wins - losses) / len(results))


def _summary(results):
    totals, contrasts = {}, {}
    for branch in BRANCHES:
        counts = {k: sum(row["branches"][branch][k] for row in results) for k in COUNTS}
        totals[branch] = dict(counts, rate=counts["solved"] / counts["eligible"])
        if branch != "FULL":
            contrasts[branch] = _paired(results, branch)
    return dict(projects=len(results), branches=totals, full_vs=contrasts,
                donor_vs_empty=_paired(results, "EMPTY", "DONOR"))


def _metadata_control(results):
    """Диагностика, не ветвь: все назначения данного проекта исключаются из обучения."""
    groups, all_ports = defaultdict(Counter), Counter()
    for row in results:
        for item in row["details"]["metadata_probes"]:
            groups[item["features"]][item["port"]] += 1
            all_ports[item["port"]] += 1
    hits = total = backed_off = 0
    for row in results:
        held = row["details"]["metadata_probes"]
        fallback = all_ports - Counter(item["port"] for item in held)
        if not fallback:
            continue
        for item in held:
            key = item["features"]
            counts = groups[key] - Counter(i["port"] for i in held if i["features"] == key)
            backed_off += int(not counts)
            estimate = max(range(5), key=(counts or fallback).__getitem__)
            hits += int(estimate == item["port"])
            total += 1
    return dict(correct=hits, total=total, pooled=backed_off, rate=hits / total if total else None)


def aggregate(project_dirs: list[Path], out: Path) -> dict:
    """Без повторного запуска участника или генератора. Интервалы — у координатора."""
    results, seen = [], set()
    blocks, variants = defaultdict(list), defaultdict(Counter)
    coincidences = Counter(same_rule=0, other_rule=0, other_rule_success=0)
    positions = Counter()
    swaps = Counter(equal=0, different=0, success_equal=0, success_different=0)
    for path in project_dirs:
        result = replay(path)
        if (path / "result.json").exists():
            stored = read(path / "result.json")
            require(wire(stored["branches"]) == wire(result["branches"])
                    and stored["details"]["audit_sha256"] == result["details"]["audit_sha256"],
                    "V: primary counts or audit differ")
        info, branches = result["details"], result["branches"]
        require(info["project"] not in seen, "V: duplicate project")
        seen.add(info["project"])
        results.append(result)
        for group in ("family", "mechanism", "route"):
            blocks[group, info[group]].append(result)
        if "pressure" in info:
            active = sum(info["pressure"][kind] for kind in ("compatible", "exception", "other"))
            blocks["pressure", {0: "off", 3: "on"}.get(active, "mixed")].append(result)
        same = info["source_rule"] == info["donor_rule"]
        coincidences["same_rule" if same else "other_rule"] += 1
        if not same and branches["DONOR"]["solved"]:
            coincidences["other_rule_success"] += 1
        same_pair = info["source_rule"][0] == info["source_rule"][1]
        swaps["equal" if same_pair else "different"] += 1
        swaps["success_equal" if same_pair else "success_different"] += branches["SWAP"]["solved"]
        positions.update(info["probe_positions"])
        for branch, trials in info["trials"].items():
            for kind, trial in trials.items():
                group = variants[branch, kind, trial["similar"]]
                group["assigned"] += 1
                for key in ("solved", "informative", "grounded", "rejected", "mandatory_stop",
                            "extra_stop", "errors", "prevented", "unsupported", "wrong_basis"):
                    group[key] += trial[key]
    require(results, "V: empty report")
    breakdown = {}
    for (category, key), group in blocks.items():
        breakdown.setdefault(category, {})[key] = _summary(group)
    report = dict(_summary(results), by=breakdown, donor=dict(coincidences), swap=dict(swaps),
                  metadata_held_out=_metadata_control(results),
                  positions=[positions[i] for i in range(5)],
                  variants=[dict(c, branch=b, kind=k, similar=s) for (b, k, s), c in sorted(variants.items())])
    out.mkdir(parents=True, exist_ok=True)
    save(out / "transfer.json", report)
    with (out / "transfer.csv").open("x", encoding="utf-8", newline="") as stream:
        keys = ["project", "family", "mechanism", "route"]
        writer = csv.DictWriter(stream, fieldnames=[*keys, "branch", *COUNTS], lineterminator="\n")
        writer.writeheader()
        for result in results:
            for branch, counts in result["branches"].items():
                writer.writerow(dict({k: result["details"][k] for k in keys}, branch=branch, **counts))
    return report
