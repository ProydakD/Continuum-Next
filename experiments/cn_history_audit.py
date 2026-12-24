"""Восстановление именно доступного префикса, отдельно от читателя и оценки исхода."""
from __future__ import annotations

from dataclasses import asdict
from hashlib import sha256
import json
from random import Random

from .cn_costs import require
from .cn_experience.history import METHODS, history


def fingerprint(obj):
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return sha256(raw.encode()).hexdigest()


def advances(item, step, row, mode):
    """В журнал попадают замеры, а не решение о сдаче или требуемый ответ."""
    measured = []
    hits = 0
    require(len(row["probes"]) <= item.task.budget and len(row["probes"]) == len(row["outcomes"]),
            "invalid number of probes")
    for method, outcome in zip(row["probes"], row["outcomes"], strict=True):
        expected = "hit" if item.fault == method else "miss"
        require(not hits and method in METHODS and outcome == expected, "impossible observation")
        hits += int(outcome == "hit")
        measured.append(item.task.report(f"{step}-{method}", method, outcome))
    require(row["attempt_cost"] == sum(x["cost"] for x in measured), "incorrect cost of probes")
    if mode == "common":
        measured = []
        if not (item.before or item.late):
            method = METHODS[(step - 1) % len(METHODS)]
            status = "hit" if item.fault == method else "miss"
            measured.append(item.task.report(f"common-{step}", method, status, issuer="technician"))
    preparation = (measured if mode == "common" else []) + list(item.releases)
    require(row["preparation_cost"] == sum(x["cost"] for x in preparation if x["status"] != "withdrawn"),
            "incorrect preparation cost")
    return measured + list(item.releases)


def verify_prefixes(manifest, rows):
    """Сверить порядок, доступную историю каждого шага и стоимость реальных проб.

    Используется только открытый генератор. Здесь нет выбора политики, trial,
    хранилища и оценки задания. Сбой сохраняет назначение и лишает следующие
    строки этой ветви доказуемого префикса до начала нового проекта.
    """
    mode = manifest["mode"]
    require(mode in ("own", "common") and manifest["generator"] == "cn.history/1"
            and manifest["steps"] % 20 == 0 and manifest["repeats"] == 1, "unexpected replay format")
    proof = manifest["candidate"] == "confirm"
    stream = iter(rows)
    validated = incomplete = 0
    for project in manifest["projects"]:
        histories = {name: [] for name in manifest["arms"]}
        rng = Random(f"{manifest['seed']}:{project}:order")
        for step, item in enumerate(history(project, manifest["steps"] // 20), 1):
            order = list(histories)
            rng.shuffle(order)
            for position, arm in enumerate(order):
                row = next(stream, None)
                require(row is not None and (project, step, position, arm) ==
                        (row["project"], row["step"], row["position"], row["arm"]), "wrong trial order")
                previous = histories[arm]
                if row["status"] != "ok" or previous is None:
                    incomplete += 1
                    histories[arm] = None
                    continue
                if proof:
                    expected = fingerprint([asdict(item.task), previous, arm])
                    require(row["prefix"] == expected, "changed proof input")
                else:
                    require(row["retrieved"] == len(previous) and row["prefix_sha256"] == fingerprint(previous),
                            f"unexpected history: {project} step {step}, arm {arm}")
                extra = advances(item, step, row, mode)
                if arm != "B0":
                    previous.extend(extra)
                if not proof:
                    require(row["published"] == (0 if arm == "B0" else len(extra)), "missing publication")
                validated += 1
    require(next(stream, None) is None, "trailing history")
    return dict(validated=validated, incomplete=incomplete)


def policy_comparison(archive, replay, answers):
    """Сверка политики на ТЕХ ЖЕ задачах; повтор не является независимым наблюдением."""
    policy = {"B1": "note", "B2": "note", "B2-fragment": "note", "B3": "note", "B5": "note",
              "B6": "planner", "START": "planner", "B7-off": "planner", "B7": "experience"}
    fields = ("first", "filtered", "final", "probes", "outcomes", "attempt_cost", "cross_task_sources",
              "proposal_receipt")

    def coordinates(row):
        return row["project"], row["step"]

    old = {}
    for row in archive:
        if row["arm"] not in policy.values():
            continue
        key = (coordinates(row), row["arm"])
        require(key not in old, "duplicate simulated choice")
        old[key] = row
    questions = {coordinates(q): q for q in answers}
    pairs = {name: dict(policy=source, same=0, changed=0, failed=0, repeats_disk=0, repeats_original=0)
             for name, source in policy.items()}
    cases = {}
    observed = set()
    for current in replay:
        arm, key = current["arm"], coordinates(current)
        if arm == "B0":
            # B0 выбирает как записка без истории; reset использует стратегию опыта.
            continue
        require((arm, key) not in observed, "duplicate replay choice")
        observed.add((arm, key))
        earlier = old[key, policy[arm]]
        counts = pairs[arm]
        question = questions[key]
        if current["status"] != "ok" or earlier["status"] != "ok":
            counts["failed"] += 1
        else:
            equal = all(earlier[field] == current[field] for field in fields)
            counts["same" if equal else "changed"] += 1
        counts["repeats_original"] += earlier["repeats_unjustified"]
        counts["repeats_disk"] += current["repeats_unjustified"]
        if not question["refusal"] and arm in ("B2", "B6", "START", "B7"):
            tally = cases.setdefault(question["case"], dict(total=0, B2=0, B6=0, START=0, B7=0))
            tally["total"] += int(arm == "B7")
            tally[arm] += current["status"] == "ok" and current["final"] in question["correct"]
    require(len(observed) == len(policy) * len(questions), "missing replay choice")
    return dict(pairs=pairs, solvable_by_case=cases, fields=list(fields), profiles=len(questions))


def paired_replay(root, read_rows):
    results = {}
    for mode in ("common", "own"):
        folder = root / "replay/long"
        results[mode] = policy_comparison(
            read_rows(root / "e5/long" / mode / "trials.jsonl.gz"),
            read_rows(folder / mode / "trials.jsonl.gz"), read_rows(folder / "truth-long.jsonl.gz"))
    return results
