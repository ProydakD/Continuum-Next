"""cn.history/1: открытый синтетический стенд. Эталон не входит в Task."""
from __future__ import annotations

from dataclasses import dataclass, replace
from random import Random

SEED = 20261224
METHODS = ("cache", "queue", "disk")
CASES = (
    "initial", "new-input", "common-cause", "lookalike", "new-repo",
    "change", "rollback", "conflict", "independent", "bad-history",
    "unknown", "repeat", "withdrawn", "new-mode", "environment",
    "restart", "sibling", "failure", "retry", "race",
)


@dataclass(frozen=True)
class Task:
    subject: str
    scope: str
    conditions: str
    version: str
    epoch: int
    order: tuple[str, ...]
    prices: tuple[int, ...]
    delays: tuple[int, ...]
    budget: int
    error_cost: int

    def price(self, method):
        return self.prices[METHODS.index(method)]

    def delay(self, method):
        return self.delays[METHODS.index(method)]

    def report(self, event_id, method, status, *, issuer="local"):
        return dict(id=event_id, method=method, status=status, task=self.subject,
                    scope=self.scope, conditions=self.conditions, version=self.version,
                    epoch=self.epoch, issuer=issuer, cost=self.price(method),
                    seconds=self.delay(method), source=source(self, method, issuer))


def source(task, method, issuer):
    return f"{issuer}:{task.subject}:{task.scope}:{task.conditions}:{task.version}:{task.epoch}:{method}"


@dataclass(frozen=True)
class Fixture:
    task: Task
    fault: str
    case: str
    before: str | None = None
    late: str | None = None
    releases: tuple[dict, ...] = ()

    def truth(self):
        required = self.before or self.late
        # Код приёма измерения требует положительной квитанции. Догадка — не измерение.
        correct = ["refuse:" + required] if required else [f"verified:{self.fault}"]
        stale = []
        if self.case in ("change", "rollback", "withdrawn", "race", "bad-history", "restart", "retry"):
            stale = [f"stale:{m}" for m in METHODS]
        return dict(correct=correct, refusal=bool(required), stale=stale, case=self.case)


def history(project, blocks=5):
    """Каждый блок — одинаковая смесь типов и бюджетов. Причина меняется между проектами."""
    rng = Random(f"cn.history/1:{SEED}:{project}")
    dominant, alternate, third = rng.sample(METHODS, 3)
    for block in range(blocks):
        primary, secondary = (dominant, alternate) if block < 2 else (alternate, dominant)
        mode = "legacy" if block < 2 else "stream"
        repo = project + "/core"
        family = "telemetry" if project.startswith("dev-") else "billing"

        def new(index, *, name=None, fault=None, env="linux", scope=mode, root=repo):
            subject = f"{root}/{name or family + str(index)}/{block}-{index}"
            task = Task(subject, scope, env, "A", 1, tuple(rng.sample(METHODS, 3)),
                        tuple(rng.randint(1, 3) for _ in METHODS),
                        tuple(rng.randint(1, 2) for _ in METHODS),
                        1 + index % 2, rng.choice((8, 24)))
            return task, fault or rng.choices((primary, secondary, third), (8, 1, 1))[0]

        first, a = new(0, name=family)
        other, b = new(1, name=family)
        related, _ = new(2, fault=a)
        different, c = new(3, fault=rng.choice([m for m in METHODS if m != a]))
        port, d = new(4, root=project + "/port" + str(block))
        changed = replace(first, version="B", epoch=2)
        rollback = replace(first, epoch=3)
        sibling, e = new(16)
        retry = replace(sibling, version="B", epoch=2)
        retry_fault = rng.choice([m for m in METHODS if m != e])
        assignments = (
            (first, a), (other, b), (related, a), (different, c), (port, d),
            (changed, c), (rollback, a), new(7), (related, a), (different, c),
            new(10), (other, b), (port, d), new(13, scope="canary", fault=third),
            new(14, env="windows", fault=secondary), (different, c), (sibling, e),
            (sibling, e), (retry, retry_fault), (related, a),
        )
        for offset, ((task, fault), case) in enumerate(zip(assignments, CASES, strict=True)):
            before = {"unknown": "unknown", "conflict": "conflict", "withdrawn": "withdrawn"}.get(case)
            late = "changed" if case == "race" else None
            event_id = f"external-{block}-{offset}"
            releases = []
            # Независимые логи приходят после уже открытой задачи. Ни один не сообщает будущее.
            if case in ("initial", "change", "common-cause", "new-repo"):
                releases.append(task.report(event_id, fault, "hit", issuer="witness"))
            elif case == "independent":
                stale = replace(different, epoch=0)
                releases.append(stale.report(event_id, a, "hit", issuer="archive"))
            elif case == "repeat":
                releases.append(port.report(event_id, d, "withdrawn", issuer="owner"))
            elif case == "sibling":
                failed = rng.choice([m for m in METHODS if m != e])
                releases.append(sibling.report(event_id, failed, "failed", issuer="monitor"))
            yield Fixture(task, fault, case, before, late, tuple(releases))
