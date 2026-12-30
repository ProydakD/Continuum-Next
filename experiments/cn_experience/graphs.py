"""Независимый малый перебор и проверка публичного Store.recheck_plan на временной БД."""
from __future__ import annotations

from itertools import combinations
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from continuum_next import Store, recheck

from .history import SEED
from .strategy import advise


def exhaustive(cases, budget):
    ids = sorted({key for case in cases for group in case for key in group})
    best = ()
    coverage = -1
    for size in range(min(len(ids), budget) + 1):
        for chosen in combinations(ids, size):
            hits = sum(all(any(key in group for key in chosen) for group in case) for case in cases)
            if hits > coverage:
                best, coverage = chosen, hits
    return list(best), coverage


def compare():
    rng = Random(SEED)
    evaluated = 0
    for _ in range(100):
        size = rng.randint(2, 7)
        cases = []
        for _ in range(rng.randint(1, 8)):
            groups = []
            for _ in range(rng.randint(1, 3)):
                group = {str(i) for i in range(size) if rng.random() < 0.4}
                if "0" in group:
                    group.add("equivalent")
                groups.append(frozenset(group))
            cases.append(groups)
        for budget in range(5):
            expected = exhaustive(cases, budget)
            observed = recheck._bundle(cases, budget)
            if (observed["check_ids"], observed["would_clear"]) != expected:
                raise AssertionError((cases, budget, expected, observed))
            evaluated += 1
    large = [[frozenset([str(i)])] for i in range(40)]
    independent = recheck._bundle(large, 8)
    if independent["would_clear"] != 8 or independent["check_ids"] != sorted(map(str, range(40)))[:8]:
        raise AssertionError("incorrect plan for independent checks")
    # После общей проверки остаётся бюджет на семь независимых выводов.
    connected = [case + [frozenset(["shared"])] for case in large]
    shared = recheck._bundle(connected, 8)
    if shared["would_clear"] != 7 or shared["check_ids"] != independent["check_ids"][:7] + ["shared"]:
        raise AssertionError("incorrect plan for shared check")
    # В цикле соседних пар нет общей обязательной проверки.
    cycle = [case + large[(i + 1) % len(large)] for i, case in enumerate(large)]
    try:
        recheck._bundle(cycle, 8)
    except ValueError as exc:
        if "too many combinations" not in str(exc):
            raise
        refusal = str(exc)
    else:
        raise AssertionError("exact search cap was silently bypassed")
    return dict(graphs=100, evaluated=evaluated, optimality_gap=0, large_refusal=refusal)


def store_check():
    with TemporaryDirectory() as root:
        path = Path(root) / "research.db"
        writer = Store(path, actor="historian", strict=True)
        keys = []
        for sources in ("ab", "b", "c"):
            key = writer.create_task("receipt", "verify", "review", version="app")["id"]
            keys.append(key)
            writer.claim_task(key, expected_revision=1)
            entries = [dict(kind="claim", id="ready", text="ready")]
            for source in sources:
                entries.append(dict(kind="evidence", id="e-" + source, claim="ready", source=source,
                                    version="old", conditions="lab", text="observed", stance="supports"))
            writer.finish_task(key, "recorded", entries=entries, conclusions=["ready"],
                               conditions="lab", expected_revision=2)
        for source in "abc":
            change = dict(conditions="lab", version="new", reason="contract changed")
            preview = writer.impact(source, **change)
            writer.impact(source, confirm=preview["digest"], **change)

        reader = Store(path, actor="reader", strict=True, create=False)
        audit = reader.audit()
        binding = dict(conditions="lab", version="app")
        plan = reader.recheck_plan(**binding, max_checks=1, strict=True)
        chosen = plan["bundle"]["check_ids"]
        advice = [advise(reader.handoff(key), **binding, recheck_plan=plan) for key in keys]
        sources = [check["source"] for check in plan["checks"] if check["id"] in chosen]
        actions = [item["action"] for item in advice]
        if (sources != ["b"] or plan["bundle"]["would_clear"] != 2 or reader.audit() != audit
                or actions != ["recheck", "recheck", "review"]):
            raise AssertionError((plan, advice))
        return dict(sources=sources, actions=actions, would_clear=2, unchanged=True)
