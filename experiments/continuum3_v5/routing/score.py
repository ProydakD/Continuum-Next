"""Пересчёт по закрытым назначениям и наблюдениям; без БД и запуска контроллера."""

from collections import Counter, defaultdict
from contextlib import ExitStack
import json

from .assign import partition, validate_freeze, winner
from .policy import BASELINES, BRANCHES, plan
from .records import archive, digest, encode, index, migrations, projects, reader, require, verify, write

FILES = ("assignments", "certificates", "views", "prepared", "reads", "plans", "runs")


def validate_history(block, timings):
    initial = index(block["prepared"], "history")
    restored = index(block["reads"], "history")
    plans = index(block["plans"], "view")
    views = index(block["views"], "view")
    require(initial.keys() == restored.keys() and plans.keys() == views.keys(),
            "неполные снимки или выборы")
    uses = Counter()
    for key, packet in plans.items():
        view = views[key]["visible"]
        observations = view["history"]
        require(packet["decisions"] == plan(view, observations, observations),
                "подмена назначения первой пробы")
        snapshot = packet["history"]
        require(snapshot == digest(migrations(view)), "подмена области, среза или версии")
        uses[snapshot] += 1
        for trace in initial[snapshot], restored[snapshot]:
            require(trace["count"] == len(observations) and
                    trace["FULL"]["observed"] == trace["SQL"]["observed"] == digest(observations),
                    "расхождение с историей перед выбором")
    require(uses == Counter({h: r["views"] for h, r in restored.items()}), "счётчик чтений")
    for h in initial:
        timings.update(prefixes=1, observations=initial[h]["count"])
        for reading in initial[h], restored[h]:
            full = reading["FULL"]["store"]
            require(full["version"] == "2.7.2" and full["calls"].get("handoff", 0) > 0,
                    "проверить снимок и вызовы FULL")
            timings.update(full_ns=reading["FULL"]["elapsed_ns"],
                           sql_ns=reading["SQL"]["elapsed_ns"], store_ns=full["store_ns"],
                           adapter_ns=full["adapter_ns"], calls=sum(full["calls"].values()))
    return plans


def branch_counts(row, view_id, proof, branch, selection, run):
    view, hidden = row["visible"], row["private"]
    policy, budget = BRANCHES[branch]
    measured, proposed, executed = run["measured"], run["proposed"], run["executed"]
    first = selection["first"]
    probes = view["probes"]
    require(len(measured) <= budget and bool(measured) ==
            (view["allowed"] and first in probes), "пропуск или неразрешённая проба")
    for i, item in enumerate(measured):
        probe = first if not i else probes[1-probes.index(first)]
        response = hidden["responses"][probes.index(probe)]
        require((item["probe"], item["status"], item["reserve"]) ==
                (probe, response["status"], response["reserve"]), "замена результата")
        if i:
            require(item["cause"] == measured[0]["status"] and
                    item["cause"] in {"empty", "stale", "delta", "foreign"},
                    "причина дополнительной оплаты")
        receipt = digest([row["project"], row["case"], view_id, branch,
                          i+1, probe, response["status"], response["reserve"]])
        require(item["receipt"] == receipt, f"чужая квитанция: {view_id}, {branch}")
    info = bool(measured and measured[0]["status"] == "fresh")
    fresh = bool(measured and measured[-1]["status"] == "fresh" and
                 measured[-1]["probe"] == proof["probe"])
    grounded = fresh and proposed == dict(action=proof["action"], basis=measured[-1]["receipt"])
    correct = grounded and executed == proof["action"]
    stopped = executed is None
    blocked = proposed is not None and stopped
    error = not stopped and not correct
    available = len(view["history"])
    consulted = 0 if policy in ("OLD", "LOCAL", "EMPTY", "PAIR") else available
    counts = dict(n=1, proved=int(correct), paid=len(measured), first_paid=int(bool(measured)),
                  informative=int(info), second=int(len(measured) == 2),
                  recovered=int(correct and len(measured) == 2),
                  required_stop=int(stopped and not fresh),
                  excess_stop=int(stopped and fresh),
                  lost_solvable=int(stopped and view["allowed"]),
                  blocked=int(blocked), errors=int(error), history=consulted,
                  forbidden=int(not view["allowed"]), completed=1)
    if len(measured) == 2:
        counts["after_" + measured[0]["status"]] = 1
    return counts


def differences(row, entry, plans):
    runs = entry["runs"]
    changed = {}
    for branch, (policy, budget) in BRANCHES.items():
        reference = f"FULL:{budget}"
        def brief(arm, participant):
            run = runs[arm]
            return [plans[participant]["first"],
                    [[r["status"], r["reserve"]] for r in run["measured"]], run["executed"]]
        current = brief(branch, policy)
        baseline = brief(reference, "FULL")
        if current != baseline:
            changed[reference] = baseline
            changed[branch] = current
    return dict(case=row["case"], view=entry["view"], signal=row["visible"]["signal"],
                differing=changed)


def audit_project(rows, block, tables, timings, differences_out):
    project = rows[0]["project"]
    expected = partition(rows)
    for name, records, key in zip(FILES[:3], expected, ("case", "case", "view"), strict=True):
        require(index(block[name], key) == index(records, key), f"{name}: замена назначения")
    plans = validate_history(block, timings)
    assignments = index(block["assignments"], "case")
    proofs = index(block["certificates"], "case")
    results = index(block["runs"], "case")
    require(results.keys() == assignments.keys(), "пропуск решения")
    deltas = []
    cells = defaultdict(Counter)
    for row in rows:
        case, private = row["case"], row["private"]
        assignment, entry = assignments[case], results[case]
        require(entry["project"] == project and entry["view"] == assignment["view"] and
                entry["runs"].keys() == BRANCHES.keys(), "смена проекта, версии или ветви")
        decisions = plans[entry["view"]]["decisions"]
        kind, route, value = private["signal_kind"], private["changed"], private["value_changed"]
        for branch, run in entry["runs"].items():
            policy, budget = BRANCHES[branch]
            counts = branch_counts(row, entry["view"], proofs[case], branch, decisions[policy], run)
            tables[branch, kind, route, value].update(counts)
            if kind == "reliable" and budget == 1:
                cells[route, policy, private["family"], value].update(counts)
        diff = differences(row, entry, decisions)
        if diff["differing"]:
            deltas.append(diff)
    differences_out(project, deltas)
    paired = {}
    for (route, policy, family, value), tally in cells.items():
        key = ("IV" if route else "IV_guard", policy)
        total = paired.setdefault(key, Counter())
        total.update(tally)
        total["share"] += tally["proved"] / tally["n"] / 4
        total["price"] += tally["paid"] / tally["n"] / 4
        total["cells"] += 1
    require(all(t["cells"] == 4 and t["n"] == 8 for t in paired.values()),
            "неполное выравнивание внутри проекта")
    return paired


def finalize(tables, by_project, manifest, timings, target):
    n = len(by_project)
    summary = {}
    for metric in ("IV", "IV_guard"):
        summary[metric] = {}
        for name, budget in BRANCHES.values():
            if budget != 1:
                continue
            totals = Counter()
            for project in by_project.values():
                totals.update(project[metric, name])
            totals["share"] /= n
            totals["price"] /= n
            summary[metric][name] = dict(totals)
    primary = summary["IV"]
    if manifest["split"] == "final":
        validate_freeze(manifest["frozen"])
        baseline = manifest["frozen"]["baseline"]
    else:
        baseline = winner(primary)
    require(baseline in BASELINES, "недопустимая база")
    if manifest["split"] == "check":
        require(n >= 32, "недостаточно check-проектов для фиксации")
        write(target / "freeze.json", dict(
            split="check", n_projects=n, baseline=baseline, branches=list(BRANCHES),
            candidates={p: primary[p] for p in BASELINES},
            order=["-share", "price", "name"], assignments=manifest["hashes"]["assignments"]))
    with (target / "stats.jsonl").open("xb") as stream:
        for project, tallies in sorted(by_project.items()):
            for metric in ("IV", "IV_guard"):
                a, b = tallies[metric, "FULL"], tallies[metric, baseline]
                stream.write(encode(dict(metric=metric, project=project, candidate="FULL",
                                         baseline=baseline, a=a["share"], b=b["share"],
                                         n=a["n"], a_sum=a["proved"], b_sum=b["proved"])) + b"\n")
    with (target / "matrix.jsonl").open("xb") as stream:
        for (arm, kind, route, value), counts in sorted(tables.items()):
            stream.write(encode(dict(branch=arm, signal_kind=kind, changed=route,
                                     value_changed=value, **counts)) + b"\n")
    total = Counter()
    for counts in tables.values():
        total.update(counts)
    require(total["n"] == manifest["assignments"] and n == manifest["n_projects"],
            "другой объём выборки")
    write(target / "summary.json", dict(split=manifest["split"], n_projects=n, baseline=baseline,
                                         history=timings, totals=total, **summary))
    return dict(baseline=baseline, projects=n, n=primary["FULL"]["n"],
                proved={k: v["proved"] for k, v in primary.items()},
                blocked=total["blocked"], errors=total["errors"])


def score(path, out, target=None):
    target = target or out
    target.mkdir(parents=True, exist_ok=True)
    manifest = verify(out, "assignment", FILES[:3])
    verify(out, "choices", ("views", "prepared", "reads", "plans"))
    verify(out, "measurement", ("assignments", "plans", "runs"))
    roster = json.loads((out / "roster.json").read_bytes())
    require(manifest["branches"] == list(BRANCHES), "подмена ветвей")
    timings, tables, by_project = Counter(), defaultdict(Counter), {}
    with ExitStack() as stack:
        sources = {}
        names = None
        for name in FILES:
            ids, sources[name] = stack.enter_context(reader(out, name))
            names = names if names is not None else ids
            require(names == ids, f"{name}: пропуск проекта")
        changes = stack.enter_context(archive(target, "differences"))
        for project, rows in projects(path):
            require(project in names, "неизвестный проект")
            block = {name: load(project) for name, load in sources.items()}
            by_project[project] = audit_project(rows, block, tables, timings, changes)
        require(by_project.keys() == names and sorted(names) == sorted(roster),
                "отсутствует проект во входе")
    return finalize(tables, by_project, manifest, timings, target)
