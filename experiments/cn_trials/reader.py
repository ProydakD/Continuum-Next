"""Только видимый пакет, прошлые отчёты и остаток бюджета. Без генератора и судьи."""
from __future__ import annotations

from functools import lru_cache
import importlib
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from continuum_next import applicability, ledger, planning
from experiments.cn_experience.history import source as note_source
from experiments.cn_experience.trial import read as archive_read

from . import digest, wire


@lru_cache(maxsize=1)
def load_fix(package):
    """Отдельное пространство модулей: даже вложенные .planning и .ledger из 2.6.1."""
    spec = importlib.util.spec_from_file_location("_p3_fix261", package / "__init__.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    if module.__version__ != "2.6.1":
        raise ValueError("not fix261")
    for name in ("ledger", "planning", "applicability"):
        loaded = importlib.import_module("." + name, module.__name__)
        if package.resolve() / (name + ".py") != Path(loaded.__file__).resolve():
            raise ValueError("unexpected control source")
    return module


def describe(task, events, by_step):
    reports = []
    for number, (step, method, result, issuer, source) in enumerate(events):
        source_task = by_step[step]
        if source_task["project"] != task["project"] or step >= task["step"]:
            raise ValueError("foreign or future report")
        reports.append(dict(id=f"r{number}", step=step, task=source_task["subject"],
                            version=source_task["version"], conditions=source_task["conditions"],
                            scope=source_task["scope"], epoch=source_task["epoch"], issuer=issuer,
                            source=source, method=method, status="failed" if result == "timeout" else result))
    return reports


class Note:
    """B2: самостоятельная сериализованная заметка с повторной проверкой квитанций."""

    def __init__(self, task, reports):
        self.view = SimpleNamespace(subject=task["subject"], epoch=task["epoch"], order=task["order"],
                                    version=task["version"], conditions=task["conditions"], scope=task["scope"],
                                    price=task["prices"].get, delay=task["delays"].get)
        withdrawn = {r["source"] for r in reports if r["status"] == "withdrawn"}
        self.body = wire([r for r in reports if r["source"] not in withdrawn])

    def record(self, method, result, source):
        view = self.view
        rows = json.loads(self.body)
        rows.append(dict(id=source, method=method, status="failed" if result == "timeout" else result,
                         task=view.subject, scope=view.scope, conditions=view.conditions, version=view.version,
                         epoch=view.epoch, issuer="local", source=note_source(view, method, "local")))
        self.body = wire(rows)

    def projection(self):
        return digest(self.body)

    def confirms(self, method):
        choice, fact, *_ = archive_read(self.view, json.loads(self.body), "note")
        return choice == "use" and fact["method"] == method

    def choose(self, limits):
        choice, _, ranking, *_ = archive_read(self.view, json.loads(self.body), "note")
        if choice != "probe":
            raise ValueError("unexpected reusable note in a fresh task")
        choices = [m for m in ranking if self.view.price(m) <= limits["cost"] and self.view.delay(m) <= limits["seconds"]]
        return choices, "note_rank" if choices else "no_eligible_probe"


def _hypothesis(method):
    return "h." + method


class Journal:
    """Публичные записи через настоящий Ledger. Один журнал на задачу, без I/O Store."""

    def __init__(self, core, task):
        self.task = task
        self.ledger = core.ledger.Ledger()
        self.core = core
        self.head = digest(task["task"])
        self.revision = 0
        self.hypotheses = [_hypothesis(m) for m in task["order"]]
        rows = [dict(kind="claim", id=h, text=h, scope=task["scope"]) for h in self.hypotheses]
        for method in task["order"]:
            target = _hypothesis(method)
            rows.append(dict(kind="experiment", id=method, risk=0, **self._fields(method),
                             outcomes=[dict(id="hit", excludes=[h for h in self.hypotheses if h != target]),
                                       dict(id="miss", excludes=[target])]))
        self.publish(rows)

    def _fields(self, method):
        return dict(text=method, version=self.task["version"], conditions=self.task["conditions"],
                    hypotheses=self.hypotheses, cost=self.task["prices"][method], seconds=self.task["delays"][method])

    def publish(self, entries):
        self.revision += 1
        self.ledger.publish(entries, "reader", self.revision)
        self.head = digest([self.head, entries])

    def packet(self):
        return self.ledger.packet(dict(id=self.task["task"], workspace=self.task["project"],
                                       revision=self.revision, head=self.head, version=self.task["version"]))

    def record(self, method, result, source):
        uid = str(self.revision)
        attempt = dict(kind="attempt", id="a" + uid, source=source, experiment=method,
                       result=result, retry_when="new input", status="failed", **self._fields(method))
        rows = []
        if result == "withdrawn":
            rows = [dict(kind="withdraw", target=a["id"], reason="no longer trusted")
                    for a in self.ledger.attempts.values() if a["source"] == source]
        else:
            if result in ("hit", "miss"):
                attempt.update(status="observed", evidence_id="e" + uid, outcome=result)
                rows.append(dict(kind="evidence", id="e" + uid, claim=_hypothesis(method),
                                 text=result, source=source, conditions=self.task["conditions"],
                                 project_version=self.task["version"], sha256=digest([source, result]),
                                 stance="supports" if result == "hit" else "contradicts"))
            rows.append(attempt)
        self.publish(rows)

    def confirms(self, method):
        evaluated = self.core.applicability.evaluate(self.packet(), version=self.task["version"],
                                                      conditions=self.task["conditions"], strict=True)
        return evaluated[_hypothesis(method)]["usable"]


def _experience(row):
    """Формула cn_experience.strategy.advise, но статистика и допуск общие с N/S."""
    count = len(row["remaining_hypotheses"])
    gain = row["gain"] / (count * (count - 1) / 2)
    probability = (1 + row["hits"]) / (2 + row["sources"])
    return (10 * probability * gain - row["cost"] - row["risk"]) / row["seconds"]


class Planner(Journal):
    def __init__(self, core, task, reports, by_step, *, objective, direct):
        super().__init__(core, task)
        self.objective = objective
        past = {}
        for row in reports:
            if row["scope"] != task["scope"]:
                continue
            step = row["step"]
            if step not in past:
                past[step] = Journal(core, by_step[step])
            past[step].record(row["method"], row["status"], row["source"])
        self.options = {}
        if core.planning is not planning:
            return
        bindings = [dict(task_id=j.task["task"], experiment=m, method=m, hit=["hit"], miss=["miss"])
                    for j in [self, *past.values()] for m in j.task["order"]]
        confirmations = [dict(experiment=m, outcome="hit", hypothesis=_hypothesis(m)) for m in task["order"]]
        policy = dict(workspace=task["project"], task_id=task["task"], version=task["version"],
                      scope=task["scope"], conditions=task["conditions"],
                      bindings=bindings, confirmations=confirmations)
        self.options = dict(policy=policy, history=[j.packet() for j in past.values()],
                            direct_confirmation=direct, objective="score" if objective == "experience" else objective)

    def projection(self):
        return digest([self.packet(), self.options.get("history"), self.options.get("policy")])

    def choose(self, limits):
        response = self.core.planning.recommend(
            self.packet(), version=self.task["version"], conditions=self.task["conditions"],
            max_seconds=limits["seconds"], max_cost=limits["cost"], max_risk=limits["risk"],
            strict=True, **self.options)
        reason = response.get("reason", "score" if response["recommended"] else "no_eligible_probe")
        if not response["recommended"]:
            return [], reason
        ranking = response["ranked"]
        if self.objective == "experience" and reason != "direct_observation_required":
            ranking = sorted(ranking, key=_experience, reverse=True)
        elif ranking[0]["id"] != response["recommended"]:
            raise ValueError("inconsistent product recommendation")
        return [r["id"] for r in ranking], reason


def open_reader(task, reports, by_step, strategy, fix):
    if strategy in ("B2", "LIST"):
        return Note(task, reports)
    core = fix if strategy == "FIX" else SimpleNamespace(ledger=ledger, planning=planning, applicability=applicability)
    policy = "N1" if strategy == "RESET" else strategy
    objective = {"S": "score", "E": "experience", "N": "note_rank", "F": "score"}[policy[0]]
    return Planner(core, task, reports, by_step, objective=objective, direct=policy.endswith("1"))
