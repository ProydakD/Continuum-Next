"""Публичные передачи, журнал до ответа прибора и только затем вызов независимого судьи."""
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..oracle.provenance import judge
from .policy import ARMS, decide
from .transfer import digest, emit, handoff, raw


def assign(out, split, projects):
    with (out / "assignments.jsonl").open("xb") as assignments, (out / "public.jsonl").open("xb") as public:
        ids = set()
        for family in projects:
            cells = Counter((r["panel"], r["cell"]) for r in family)
            if len(cells) != 16 or set(cells.values()) != {2} or len({r["project"] for r in family}) != 1:
                raise ValueError("unbalanced pilot")
            for row in family:
                if row["case"] in ids:
                    raise ValueError("repeated case")
                ids.add(row["case"])
                data = {k: row[k] for k in ("project", "case", "panel", "cell", "pair")}
                data.update(split=split, visible_sha=digest(row["visible"]))
                emit(public, dict(**data, visible=row["visible"]))
                for arm in ARMS:
                    emit(assignments, dict(**data, arm=arm))


def solve(assignment, image, instrument, log, timings):
    visible = json.loads(image)
    if assignment["visible_sha"] != digest(visible):
        raise ValueError("transmission failure")
    trail, steps = [], []
    while True:
        t = perf_counter_ns()
        plan = decide(assignment["arm"], visible, steps)
        elapsed = perf_counter_ns() - t
        step = len(steps)
        emit(timings, {**assignment, "step": step, "search_ns": elapsed})
        description = dict(**assignment, step=step, state_sha=digest([visible, steps]),
                           version=visible["version"], env=visible["env"])
        # Запрос и весь прогноз записываются до получения какого-либо результата.
        action = plan["action"]
        emit(log, dict(**description, phase="choice", plan=plan))
        if action is None:
            answer = dict(steps=steps, decision=plan["decision"], groups=plan["groups"],
                          fault=plan["fault"])
            return answer, trail, plan["reason"]
        if action["cost"] > plan["remaining"] or action["id"] in {s["id"] for s in steps}:
            raise ValueError("invalid action or budget")
        reply = instrument(action["id"])
        receipt = dict(id=action["id"], reply=reply)
        steps.append(receipt)
        # Для связи parent — именно подтверждённая физическая группа (null при отказе).
        # У доверенного повтора собственный корень: id оплаченного прибора.
        item = dict(action=action["id"], kind=action["kind"], cost=action["cost"],
                    parent=reply if action["kind"] == "link" else action["id"], result=reply)
        emit(log, dict(**description, phase="receipt", **item))
        trail.append(item)


def execute(out, projects, wheel):
    assignments = iter(json.loads(line) for line in (out / "assignments.jsonl").read_bytes().splitlines())
    with (out / "events.jsonl").open("xb") as log, (out / "times.jsonl").open("xb") as timings, \
            (out / "submissions.jsonl").open("xb") as submissions, \
            (out / "handoff.jsonl").open("xb") as transfers:
        for family in projects:
            project = family[0]["project"]
            start = perf_counter_ns()
            # Совпадающая публичная часть хранится один раз. Ветки начинают с новой
            # десериализации неизменяемых байт, не имеют общего изменяемого состояния.
            images = list(dict.fromkeys(raw(r["visible"]) for r in family))
            copies = {}
            with TemporaryDirectory(dir=out) as d:
                for engine in ("FULL", "SQL"):
                    restored, checks = handoff(engine, Path(d) / engine, wheel, images)
                    copies[engine] = dict(zip(images, restored))
                    emit(transfers, dict(project=project, **checks))
            for row in family:
                key = raw(row["visible"])
                for arm in ARMS:
                    task = next(assignments)
                    if (task["case"], task["arm"]) != (row["case"], arm):
                        raise RuntimeError("assignment order")
                    image = copies["SQL" if arm == "SQL" else "FULL"][key]
                    answer, actions, reason = solve(
                        task, image, row["hidden"]["replies"].__getitem__, log, timings)
                    emit(submissions, dict(**task, answer=answer, actions=actions, reason=reason))
            emit(timings, dict(project=project, project_execution_ns=perf_counter_ns()-start))
    if next(assignments, None) is not None:
        raise RuntimeError("unconsumed assignments")


def score(out, projects):
    # Все итоговые решения split уже сохранены на диск. Никто из решателей не получает вердикты.
    cases = {r["case"]: r for family in projects for r in family}
    with (out / "submissions.jsonl").open("rb") as stream, (out / "scores.jsonl").open("xb") as final:
        for line in stream:
            sub = json.loads(line)
            row = cases[sub["case"]]
            verdict = judge(row["visible"], row["hidden"], sub["answer"])
            if verdict["cost"] != sum(p["cost"] for p in sub["actions"]):
                raise RuntimeError("receipt cost differs")
            if len(verdict["answers"]) > 1 and len(verdict["witnesses"]) != 2:
                raise RuntimeError("missing ambiguity witnesses")
            emit(final, dict(**sub, **verdict))
