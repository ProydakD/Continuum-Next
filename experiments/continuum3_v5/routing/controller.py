"""Исполнение после фиксации общего первого выбора. Нет доступа к сертификатам."""

from .policy import BRANCHES, propose
from .records import archive, digest, index, projects, reader, require, seal, verify


def gate(objective, measurement, proposal):
    """Доверенная сторона контроллера сверяет предложение с собственным замером."""
    if not objective["allowed"]:
        return None, "forbidden"
    if proposal is None:
        status = measurement["status"]
        return None, "declined" if status == "fresh" else status
    if measurement["status"] != "fresh" or proposal.get("basis") != measurement["receipt"]:
        return None, "unproven"
    capacity = min(x // y for x, y in zip(objective["stock"], objective["kit"], strict=True))
    target = "confirm" if capacity - measurement["reserve"] >= objective["demand"] else "reject"
    return (target, "proved") if proposal.get("action") == target else (None, "invalid_action")


def attempt(objective, probes, choice, budget, identity, responses):
    """Первая проба предрешена. Вторую определяет только неинформативный ответ."""
    measured, proposal, executed = [], None, None
    first = choice["first"]
    if not objective["allowed"]:
        reason = "forbidden"
    elif first not in probes:
        reason = "skipped" if first is None else "invalid_probe"
    else:
        pos = probes.index(first)
        for step in range(1, budget+1):
            reply = responses[pos]
            probe = probes[pos]
            receipt = digest([*identity, step, probe, reply["status"], reply["reserve"]])
            item = dict(probe=probe, receipt=receipt, **reply)
            if measured:
                item["cause"] = measured[-1]["status"]
            measured.append(item)
            proposal = propose(objective, item.copy())
            executed, reason = gate(objective, item, proposal)
            if proposal is not None or reply["status"] in ("fresh", "forbidden"):
                break
            if step < budget:
                require(choice["if_uninformative"] == probes[1-pos], "не зафиксирована вторая проба")
                pos = probes.index(choice["if_uninformative"])
    return dict(measured=measured, proposed=proposal, executed=executed, reason=reason)


def execute(row, assignment, decisions):
    visible = row["visible"]
    objective = {k: visible[k] for k in ("allowed", "stock", "kit", "demand")}
    runs = {}
    for branch, (policy, budget) in BRANCHES.items():
        identity = (row["project"], row["case"], assignment["view"], branch)
        runs[branch] = attempt(objective, visible["probes"], decisions[policy],
                               budget, identity, row["private"]["responses"])
    return dict(project=row["project"], case=row["case"], view=assignment["view"], runs=runs)


def observe(path, out):
    manifest = verify(out, "assignment", ("assignments", "views"))
    verify(out, "choices", ("views", "prepared", "reads", "plans"))
    require(manifest["branches"] == list(BRANCHES), "другая схема ветвей")
    seen, count = set(), 0
    with (reader(out, "assignments") as (project_ids, assignments),
          reader(out, "plans") as (fixed_ids, fixed), archive(out, "runs") as save):
        require(project_ids == fixed_ids, "отсутствуют предзаписанные выборы")
        for project, rows in projects(path):
            seen.add(project)
            assigned = index(assignments(project), "case")
            choices = index(fixed(project), "view")
            require(assigned.keys() == index(rows, "case").keys(), "состав назначений")
            require(choices.keys() == {a["view"] for a in assigned.values()}, "состав выборов")
            results = []
            for row in rows:
                a = assigned[row["case"]]
                require(a["row_sha256"] == digest(row) and a["view"] == digest(row["visible"]),
                        "смена входа после выбора")
                results.append(execute(row, a, choices[a["view"]]["decisions"]))
            save(project, results)
            count += len(results)
        require(seen == project_ids and count == manifest["cases"], "неполный набор")
    seal(out, "measurement", ("assignments", "plans", "runs"))
    return dict(cases=count, assignments=count*len(BRANCHES))
