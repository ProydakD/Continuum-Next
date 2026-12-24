"""Программный читатель и отдельный исполнитель только синтетических проб."""
from __future__ import annotations

import json
from time import perf_counter_ns

from continuum_next import planning

from .history import METHODS, source
from .strategy import advise

PRIMARY = ("order", "cheapest", "static", "note", "planner", "experience")


def wire(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()


def current(task, report):
    return (report["task"] == task.subject and report["scope"] == task.scope
            and report["version"] == task.version and report["conditions"] == task.conditions
            and report["epoch"] == task.epoch
            and report["source"] == source(task, report["method"], report["issuer"]))


def packet(task, attempts):
    plans = []
    for method in task.order:
        plans.append(dict(kind="experiment", id=method, hypotheses=list(METHODS), text=method,
                          risk=0, seconds=task.delay(method), cost=task.price(method),
                          version=task.version, conditions=task.conditions, outcomes=[
                              dict(id="hit", excludes=[m for m in METHODS if m != method]),
                              dict(id="miss", excludes=[method])]))
    rows = []
    for r in attempts:
        row = dict(id=r["id"], text=r["method"], hypotheses=list(METHODS), source=r["source"],
                   version=task.version, conditions=task.conditions, experiment=r["method"])
        if r["status"] == "failed":
            row.update(status="failed")
        else:
            row.update(status="observed", outcome=r["status"])
        rows.append(row)
    return dict(task=dict(id="probe", revision=len(rows) + 1, head=task.subject),
                claims=[dict(id=m, state="open") for m in METHODS],
                experiments=plans, attempts=rows)


def note_rank(task, reports):
    """Самостоятельная проверяемая заметка: источники, версия, область, следующая проба."""
    # Ровно те же наблюдения, но без Next и без скрытой правильной причины.
    applicable = [r for r in reports if r["conditions"] == task.conditions
                  and r["scope"] == task.scope and r["version"] == task.version]
    rates = {}
    for method in task.order:
        observations = {r["source"]: r["status"] for r in applicable if r["method"] == method}
        rates[method] = (1 + sum(status == "hit" for status in observations.values())) / (2 + len(observations))
    return sorted(task.order, key=lambda m: (-rates[m], task.price(m), task.delay(m)))


def read(task, history, arm):
    """Не получает Fixture, метки, будущие измерения или ответы других вариантов."""
    if arm == "no-links":
        history = [r for r in history if r["task"] == task.subject]
    if arm not in ("no-compact", "note"):
        history = [r for r in history if r["task"] == task.subject
                   or (r["scope"], r["version"], r["conditions"]) == (task.scope, task.version, task.conditions)]
    if arm == "note":
        # Полная заметка с результатами, ценами, идентификаторами источников и правилом повтора.
        document = wire(dict(receipts=history, retry_when="subject, version, epoch or environment changes"))
        history = json.loads(document)["receipts"]
    else:
        document = wire(history)
        history = json.loads(document)
    size = len(document)
    if any(r["status"] == "withdrawn" and current(task, r) for r in history):
        return "refuse:withdrawn", None, [], [], size
    reports = [r for r in history if r["status"] != "withdrawn"]
    linked = [r for r in reports if current(task, r)]
    facts = [r for r in linked if r["status"] == "hit"]
    if arm == "no-pruning":
        facts = [r for r in reports if r["task"] == task.subject and r["status"] == "hit"]
    if facts and arm != "no-facts":
        return "use", facts[-1], [], [], size
    attempts = [r for r in linked if r["status"] != "hit"]
    tried = {r["method"] for r in attempts}
    if arm == "order":
        ranked = task.order
    elif arm == "cheapest":
        ranked = sorted(task.order, key=task.price)
    elif arm == "static":
        ranked = METHODS
    elif arm == "note":
        ranked = [m for m in note_rank(task, reports) if m not in tried]
    elif arm == "planner":
        choice = planning.recommend(packet(task, attempts), version=task.version,
                                    conditions=task.conditions, strict=True)
        ranked = [r["id"] for r in choice["ranked"]]
    elif arm == "no-advice":
        ranked = [m for m in task.order if m not in tried]
    else:
        choice = advise(packet(task, attempts), version=task.version, conditions=task.conditions,
                        history=reports, scope=task.scope, error_cost=task.error_cost)
        ranked = [r["id"] for r in choice["ranking"]]
    sources = []
    if ranked and arm not in ("static", "order", "cheapest", "no-advice", "planner"):
        sources = [r["id"] for r in reports
                   if r["method"] == ranked[0] and r["scope"] == task.scope and r["version"] == task.version
                   and r["conditions"] == task.conditions and r["task"] != task.subject]
    return "probe", None, list(ranked), sources, size


def trial(fixture, history, arm, step, completed, reader=read):
    """Сначала выбор, затем программная сверка, затем сдача. Обратная связь — только замеры."""
    task = fixture.task
    choice, fact, ranked, sources, size = reader(task, history, arm)
    if choice == "use":
        valid = current(task, fact)
        first = ("verified:" if valid and not fixture.before else "stale:") + fact["method"]
    elif choice == "probe":
        first = "probe:" + ranked[0] if ranked else "abstain"
    else:
        first = choice

    filtered = first
    if fixture.before:
        filtered = "refuse:" + fixture.before
    elif first.startswith("stale:"):
        # При устаревшем основании повторяем выбор только по свежим наблюдениям.
        _, replacement, ranked, sources, reload_size = reader(task, history, "experience")
        size += reload_size
        if replacement:
            filtered = "verified:" + replacement["method"]
        else:
            filtered = "probe:" + ranked[0] if ranked else "abstain"
    receipts = []
    repeats = 0
    final = filtered
    if filtered.startswith("probe:"):
        final = "inconclusive"
        for method in ranked[:task.budget]:
            repeats += int(any(r["method"] == method and current(task, r) for r in completed))
            status = "hit" if fixture.fault == method else "miss"
            receipts.append(task.report(f"{step}-{method}", method, status))
            if status == "hit":
                final = f"verified:{method}"
                break
    if fixture.late:
        if arm != "no-acceptance":
            final = "refuse:" + fixture.late
        elif final.startswith("verified:"):
            final = "stale:" + final.split(":")[1]
    result = dict(first=first, filtered=filtered, final=final,
                  reason=fixture.late if final == "refuse:changed" else final.split(":")[0],
                  repeats_unjustified=repeats, observed_ns=perf_counter_ns(),
                  proposal_receipt=fact["id"] if fact else None, cross_task_sources=sources,
                  probes=[r["method"] for r in receipts], transfer=bool(sources and receipts),
                  outcomes=[r["status"] for r in receipts],
                  attempt_cost=sum(r["cost"] for r in receipts),
                  probe_seconds=sum(r["seconds"] for r in receipts), context_bytes=size,
                  first_hit=bool(receipts) and receipts[0]["status"] == "hit",
                  reused=filtered.startswith("verified:"))
    return result, receipts
