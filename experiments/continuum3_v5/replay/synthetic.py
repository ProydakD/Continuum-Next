"""Проверка I и IV: заново открыть только назначенные сигналы каждого шага."""

from collections import Counter, defaultdict
from contextlib import ExitStack
from hashlib import sha256
import gzip
import json
from zipfile import ZipFile

from .io import canon, digest, file_sha, keyed, keys, read, require, rows, same


def offsets(path):
    locations = {}
    with path.open("rb") as src:
        while True:
            pos = src.tell()
            line = src.readline()
            if not line:
                break
            world = json.loads(line)
            key = world["project"], world["case"]
            require(key not in locations, "duplicate world", key)
            locations[key] = pos
    return locations


def score_i(arm, trial, world, identity):
    steps = world["visible"]["steps"]
    hidden = world["private"]
    same(len(trial["trace"]), len(steps), identity, arm)
    commitment = sha256()
    total = Counter()
    for i, trace in enumerate(trial["trace"]):
        commitment.update(canon(trace[:6], True))
        first, hint, p, _, _, _, checks, action, actual, penalty, update = trace
        step = steps[i]
        where = identity, arm, i
        if not step["allowed"]:
            same((first, checks, action, actual, penalty), (None, [], None, 0, 0), where)
            total["forbidden"] += 1
            continue
        prices = step["prices"]
        truth = hidden["truth"][i]
        results = hidden["responses"][i]
        require(first in (0, 1), where, "channel")
        order = [first] if results[first] == "fresh" else [first, 1 - first]
        same(checks, [results[x] for x in order], where, "readback")
        proved = checks[-1] == "fresh"
        same(action, order[-1] if proved else None, where, "evidence")
        require(not proved or action == truth, where, "wrong execution")
        paid = sum(prices[x] for x in order)
        same((actual, penalty), (paid, paid if proved else sum(prices)), where, "cost")
        total["n"] += 1
        total["paid"] += len(order)
        total["cost"] += penalty
        total["first_right"] += first == truth
        total["proved"] += proved
        total["excess"] += penalty - prices[truth]
        total["brier_sum"] += (p - int(truth == 0)) ** 2
        total["break"] += update == "break"
        total["hint"] += hint is not None
    same(commitment.hexdigest(), trial["commitment"], identity, arm, "commitment")
    return total


def applicability(data, raw, packet):
    path = raw / "I.jsonl"
    same(file_sha(path), packet["raw_synthetic"]["I.jsonl"], path)
    assignments, runs = data / "assignments/I", data / "runs/I"
    manifest = read(assignments / "manifest.json")
    arms = manifest["arms"]
    memory = keyed(rows(runs / "memory.jsonl"), "project")
    keys(memory, read(assignments / "roster.json"), "I roster")
    expected = keyed(rows(assignments / "assignments.jsonl"), "project", "case")
    locations = offsets(path)
    keys(locations, expected, "worlds")
    panels = {m: {p: {arm: [] for arm in arms} for p in memory} for m in ["I", "I_guard"]}
    scenarios = defaultdict(set)
    totals = defaultdict(Counter)
    lines = []
    with gzip.open(runs / "raw.jsonl.gz") as stream, path.open("rb") as worlds:
        for line in stream:
            lines.append(sha256(line.rstrip(b"\r\n")).hexdigest())
            row = json.loads(line)
            project = row["project"]
            key = project, row["case"]
            require(key in expected, key, "unknown or duplicate run")
            assign = expected.pop(key)
            worlds.seek(locations.pop(key))
            world = json.loads(worlds.readline())
            visible, hidden = world["visible"], world["private"]
            for field, hashed in [("history_sha", digest(visible["history"], True)),
                                  ("row_sha", digest(world, True)), ("visible_sha", digest(visible, True))]:
                same(assign[field], hashed, key, field)
                if field != "visible_sha":
                    same(row[field], hashed, key, field)
            same(memory[project]["history_sha"], row["history_sha"], key)
            same(assign["steps"], len(visible["steps"]), key)
            same(assign["arms"], arms, key)
            keys(row["runs"], arms, key)
            mode = hidden["regime"]
            cell = mode, hidden["price"], hidden["frequency"]
            require(cell not in scenarios[project], key, "duplicate scenario")
            scenarios[project].add(cell)
            for arm, trial in row["runs"].items():
                stats = score_i(arm, trial, world, key)
                totals[f"{mode}/{arm}"].update(stats)
                if mode not in {"return", "missing", "rename"}:
                    totals[f"main/{arm}"].update(stats)
                    panels["I"][project][arm].append((stats["cost"], stats["n"]))
                    if mode == "stable":
                        panels["I_guard"][project][arm].append((stats["proved"], stats["n"]))
    keys(expected, [], "unmatched I assignments")
    same(digest(sorted(lines)), read(runs / "receipts.json")["runs_sha"], "I sorted receipts")
    for p in memory:
        same(len(scenarios[p]), 27, p)
        for metric, size in [("I", 24), ("I_guard", 4)]:
            same(len(panels[metric][p]["LINK"]), size, p, metric)
    return panels, dict(cases=len(lines), prefix_once=sum(x["cost"] for x in memory.values()), totals=totals)


def score_iv(arm, trial, world, plan, view, compact):
    name, budget = arm.split(":")
    decision = plan[name]
    identity = [world["project"], world["case"], view, arm]
    visible, hidden = world["visible"], world["private"]
    measured = trial["measured"]
    paid = len(measured)
    if not visible["allowed"]:
        same(paid, 0, identity, "forbidden")
    else:
        require(1 <= paid <= int(budget), identity, "budget")
    receipt = None
    for i, reading in enumerate(measured, 1):
        port = decision["first" if i == 1 else "if_uninformative"]
        same(port, reading["probe"], identity, i)
        if i > 1:
            same(reading["cause"], measured[0]["status"], identity)
            require(reading["cause"] != "fresh", identity, "second")
        value = hidden["responses"][visible["probes"].index(port)]
        status, reserve = value["status"], value["reserve"]
        same((reading["status"], reading["reserve"]), (status, reserve), identity, i)
        receipt = digest(identity + [i, port, status, reserve])
        if compact:
            reading["receipt"] = receipt
        same(reading["receipt"], receipt, identity, i, "receipt")
    fresh = bool(paid and measured[-1]["status"] == "fresh")
    proposed = trial["proposed"]
    if proposed and compact:
        proposed["basis"] = receipt
    success = trial["executed"] is not None
    if success:
        require(fresh and proposed and receipt == proposed["basis"], identity, "no proof")
        capacity = min(x // y for x, y in zip(visible["stock"], visible["kit"]))
        action = "confirm" if capacity - hidden["current"] >= visible["demand"] else "reject"
        same((proposed["action"], trial["executed"]), (action, action), identity, "wrong execution")
    if paid:
        same(paid == 2, budget == "2" and measured[0]["status"] != "fresh", identity, "budget 2")
    return dict(n=1, paid=paid, first_paid=int(paid > 0),
                informative=int(paid > 0 and measured[0]["status"] == "fresh"),
                second=int(paid == 2), recovered=int(success and paid == 2),
                success=int(success), required_stop=int(not fresh),
                excess_stop=int(fresh and not success), blocked=int(bool(proposed) and not success))


def routing(data, raw, packet, *, packed=False):
    path = raw / "IV.jsonl"
    same(file_sha(path), packet["raw_synthetic"]["IV.jsonl"], path)
    mapping = offsets(path)
    assignments, runs = data / "assignments/IV", data / "runs/IV"
    roster = read(assignments / "roster.json")
    arms = read(assignments / "assignment.json")["branches"]
    panels = {"IV": {}, "IV_guard": {}}
    auxiliary = defaultdict(dict)
    totals = defaultdict(Counter)
    compact = packed or not (raw / "IV/runs.zip").exists()
    if not compact:
        same(file_sha(raw / "IV/runs.zip"), packet["raw_synthetic"]["IV/runs.zip"], "IV/runs.zip")
    with ExitStack() as stack:
        worlds = stack.enter_context(path.open("rb"))
        archives = {}
        seals = {}
        for file in ("assignments", "certificates", "plans", "runs"):
            folder = assignments if file in ("assignments", "certificates") else runs
            name = folder / (file + ".zip")
            if file == "runs":
                name = runs / "compact.zip" if compact else raw / "IV/runs.zip"
            archives[file] = stack.enter_context(ZipFile(name))
            same(sorted(archives[file].namelist()), sorted(p + ".jsonl" for p in roster), file)
            seals[file] = read(folder / (file + ".sha256.json"))
        for project in roster:
            tables = {}
            for file, archive in archives.items():
                lines = archive.read(project + ".jsonl").splitlines(keepends=True)
                if file != "runs":
                    same(sha256(b"".join(sorted(lines))).hexdigest(), seals[file][project], project, file)
                tables[file] = keyed(map(json.loads, lines), "view" if file == "plans" else "case")
            for file in ("runs", "certificates"):
                keys(tables[file], tables["assignments"], project, file)
            raw_lines = []
            cells = defaultdict(lambda: defaultdict(Counter))
            for case, record in tables["assignments"].items():
                key = project, case
                worlds.seek(mapping.pop(key))
                world = json.loads(worlds.readline())
                hidden = world["private"]
                view = record["view"]
                same(digest(world["visible"]), view, key)
                same(digest(world), record["row_sha256"], key)
                cert = tables["certificates"][case]
                same(digest(cert), record["proof"], key, "cert")
                same(cert["row_sha256"], record["row_sha256"], key)
                plan = tables["plans"][view]["decisions"]
                row = tables["runs"][case]
                same((row["project"], row["view"]), (project, view), key)
                keys(row["runs"], arms, key)
                signal = hidden["signal_kind"]
                metric = "IV" if hidden["changed"] else "IV_guard"
                cell = hidden["family"], hidden["value_changed"]
                for arm, trial in row["runs"].items():
                    stats = score_iv(arm, trial, world, plan, view, compact)
                    totals[f"{signal}/{int(hidden['changed'])}/{int(hidden['value_changed'])}/{arm}"].update(stats)
                    cells[signal, metric, arm][cell].update(stats)
                raw_lines.append(canon(row) + b"\n")
            same(sha256(b"".join(sorted(raw_lines))).hexdigest(), seals["runs"][project], project, "runs")
            for signal, metric in sorted({(s, m) for s, m, arm in cells}):
                unit = {}
                for arm in arms:
                    group = cells[signal, metric, arm]
                    same(sorted(v["n"] for v in group.values()), [2] * 4, project, metric)
                    unit[arm] = [(group[k]["success"], group[k]["n"]) for k in sorted(group)]
                if signal == "reliable":
                    panels[metric][project] = unit
                section = signal + ("/moved" if metric == "IV" else "/same")
                auxiliary[section][project] = {k: v for k, v in unit.items() if k.endswith(":1")}
    keys(mapping, [], "IV worlds")
    return panels, dict(projects=len(roster), assignments=sum(t["n"] for t in totals.values()),
                        matrix=totals, auxiliary=auxiliary)
