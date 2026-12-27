"""Антицепь планов для общего стенда и штатный план 2.7.4 на тех же вариантах."""
from pathlib import Path
from tempfile import TemporaryDirectory

from .clients import CLIENTS, CODE, digest


def menu():
    # Каждый пакет — самостоятельный вызов клиентов одной версии на одном снимке.
    return {**{"one." + name: [name] for name in CLIENTS},
            "presentation": ["cell0", "heading", "length", "linked", "walk", "wire", "copy"],
            "routing": ["cell1", "cell2", "cell3", "route", "alias"],
            "all": list(CLIENTS)}


PACKS = menu()
PRICE = {key: 1 + 4 * len(members) for key, members in PACKS.items()}


def minsets(goals, targets, options, facts=(), revoked=()):
    """AND целей на одной координате, OR подходящих измерений. Не прогноз результата.

    options: {проверка: (координата, покрываемые цели)}.
    facts: (координата, цель, поддерживает, отозвано). Активное опровержение блокирует.
    """
    solutions = set()
    for target in targets:
        if not all(target) or set(goals).intersection(revoked):
            continue
        present = {goal: set() for goal in goals}
        for coordinate, goal, support, withdrawn in facts:
            if coordinate == target and goal in present and not withdrawn:
                present[goal].add(support)
        if any(False in active for active in present.values()):
            continue
        partial = {frozenset()}
        for goal, active in present.items():
            if active:
                continue
            choices = [name for name, (coordinate, covers) in options.items()
                       if coordinate == target and goal in covers]
            extended = {s | {name} for s in partial for name in choices}
            partial = {s for s in extended if not any(t < s for t in extended)}
        solutions |= partial
    return [sorted(s) for s in solutions if not any(t < s for t in solutions)]


def order(plans, prices):
    return sorted(plans, key=lambda p: (sum(prices[key] for key in p), len(p), p))


def optimize(goals, target):
    options = {name: (target, members) for name, members in PACKS.items()}
    ranked = order(minsets(goals, [target], options), PRICE)
    return dict(chosen=ranked[0] if ranked else None,
                plans=[dict(checks=p, cost=sum(PRICE[key] for key in p)) for p in ranked])


def stock_plan(goals, old, target, scratch):
    """Стенд из штатного журнала. Условия кодируют снимок поставщика, версия — клиента."""
    from continuum_next import Store

    with TemporaryDirectory(dir=scratch) as root:
        store = Store(Path(root) / "trial.db", strict=True)
        version, env = target
        key = store.create_task("Projection", "Replay", "Verify", version=version)["id"]
        store.claim_task(key, expected_revision=1)
        entries = []
        for name in goals:
            entries.append(dict(kind="claim", id=name, text=name, test="client pack"))
            for check, members in PACKS.items():
                if name in members:
                    entries.append(dict(kind="evidence", id="obs." + check + "." + name, claim=name,
                                        source=check, stance="supports", conditions=old, text="previous",
                                        sha256=digest([CODE, check, old])))
        entries.extend([dict(kind="claim", id="report", text="batch decisions", requires=goals),
                        dict(kind="evidence", id="report.obs", claim="report", source="contract",
                             conditions=env, text="contract", stance="supports", sha256=version)])
        store.checkpoint_task(key, "recorded", "recheck", expected_revision=2, entries=entries)
        plan = store.recheck_plan(strict=True, version=version, conditions=env, max_checks=1)
        names = {check["id"]: check["source"] for check in plan["checks"]}
        bundle = plan["bundle"]
        chosen = [names[uid] for uid in bundle["check_ids"]]
        return dict(chosen=chosen if bundle["would_clear"] == bundle["total"] else None,
                    bundle=bundle, options=sorted(names.values()), snapshot=plan["snapshot"])


def covers(goals, selected):
    if selected is None or any(key not in PACKS for key in selected):
        return False
    return set(goals) <= {name for key in selected for name in PACKS[key]}
