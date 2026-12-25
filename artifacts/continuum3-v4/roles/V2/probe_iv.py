"""IV. Факторная проверка внешних условий и проба повторной записи старой сверки."""
from collections import Counter
from copy import deepcopy
from fractions import Fraction

from run import projects, line, sha
from experiments.continuum3_v4 import adaptation_controls as ac
from experiments.continuum3_v4.adaptation import ADAPT
from experiments.continuum3_v4.adaptation_records import execute
from experiments.continuum3_v4.adaptation_policy import Policy
from experiments.continuum3_v4.memory import Memory


def validate(p, h):
    # Строим потенциальные исходы с нуля по исходному режиму и трем поворотам.
    pivot = h["s"]
    assert 49 <= pivot <= 65
    first = p["scenarios"]["000"]
    assert len({t["id"] for t in first}) == 128
    assert len(p["scenarios"]) == 8
    for flags, tasks in p["scenarios"].items():
        visits = [0, 0]
        before = h["initial"]
        states = h["scenarios"][flags]
        for j, t in enumerate(tasks):
            a = first[j]["area"]
            visits[a] += 1
            assert t["id"] == first[j]["id"] and a == t["area"] and t["budget"] == 4
            assert t["audit"] == (visits[a] % 4 == 0)
            toggles = flags if a == 0 and j + 1 >= pivot else "000"

            def rotate(key, factor, bit):
                arr = before[a][key]
                shift = h["shifts"][factor] * int(toggles[bit])
                return [arr[(i + shift) % 3] for i in range(3)]

            assert t["costs"] == rotate("costs", "price", 2)
            assert t["durations"] == rotate("durations", "price", 2)
            draw = h["scenarios"]["000"][j]["draw"]
            dist = rotate("weights", "frequency", 1)
            cause = next(i for i in range(3) if draw < sum(dist[:i + 1]))
            method = rotate("methods", "rule", 0)[cause]
            valid = [None] * 3
            valid[method] = cause
            assert states[j] == dict(draw=draw, cause=cause, method=method, outcomes=valid)
        assert visits == [64, 64]


def expected_order(plan, prices):
    def rank(m):
        total = 0
        for c, freq in enumerate(plan["frequencies"]):
            observed = plan["hits"][c]
            total += Fraction(1 + freq) * (1 + observed[m]) / (3 + sum(observed))
        return -total / prices[m], m
    return sorted(range(3), key=rank)


def identity(event, value):
    return value


def replay(p, h):
    counts = Counter()
    for name in ("ADAPT", "WINDOW32", "KEEP", "RESET"):
        for cell, tasks in p["scenarios"].items():
            policy, renamed = Policy(name, ADAPT), Policy(name, ADAPT)
            for k, task in enumerate(tasks):
                world = h["scenarios"][cell][k]
                modified = dict(reversed(list(dict(task, id="task-" + str(128 - k)).items())))
                log, other = {}, {}

                def log_event(key, value):
                    log[key] = value
                    return value

                def log_other(key, value):
                    other[key] = value
                    return value

                if k == 80:
                    # Одна история, меняются только пары (цена, длительность), до замера.
                    shadow = deepcopy(policy)
                    copied = deepcopy(policy)
                    repriced = dict(task, costs=task["costs"][1:] + task["costs"][:1],
                                    durations=task["durations"][1:] + task["durations"][:1])
                    before, after = shadow.plan(task), copied.plan(repriced)
                    assert all(before[key] == after[key] for key in ("basis", "hits", "frequencies"))
                    assert expected_order(after, repriced["costs"]) == after["order"]
                    counts["rerank"] += int(before["order"] != after["order"])
                    counts["reprice"] += 1
                row = execute(policy, task, world, log_event)
                alt = execute(renamed, modified, world, log_other)
                assert row.counts == {**alt.counts, "context_bytes": row.counts["context_bytes"],
                                      "logical_write_bytes": row.counts["logical_write_bytes"]}
                assert log["proposal"]["order"] == other["proposal"]["order"]
                assert log["proposal"]["order"] == expected_order(log["proposal"], task["costs"])
                assert row.counts["audit_cost"] == int(task["audit"])
                assert row.counts["probe_cost"] <= 4 and not row.counts["error"]
                counts["same_rank"] += 1
                counts["audit"] += row.counts["audit_cost"]
                counts["forbidden"] += int(not row.counts["eligible"])
    return counts


def aged_receipt(out, mode):
    # Свежая ревизия записи, но НЕ свежая сверка: те же задание, ключ и содержимое.
    path = out / mode
    log = []
    with Memory(path, mode, batch_size=8, page_size=3) as m:
        for i, (cause, probes) in enumerate([(0, [0]), (1, [0, 1]), (2, [2]), (0, [0])], 1):
            ac._pay(m, log, ac._task(0, i), cause, cause, probes)
        ac._block(m, log, "conflict")
        for i in range(5, 38):
            ac._pay(m, log, ac._task(1, i), 1, 1, [1])
        m.restart()
        blocked = ac._snapshot(m)
        assert not blocked["WINDOW32"]["plan"]["basis"]
        assert all(obj["plan"]["allowed"] == [1] for obj in blocked.values())
        key = "audit.0.4"
        prior = m.record(key)
        ban = m.record("ban.0.0")
        assert not ac._release(m, key)
        reissued = m.put(key, prior["value"], metadata=prior["metadata"])
        m.restart()
        reopened = ac._release(m, key)
        m.restart()
        assert bool(m.get("ban.0.0")) != reopened
        return dict(mode=mode, identity=key, proof=prior["value"], old=prior["revision"],
                    ban=ban["revision"], rewritten=reissued, released=reopened,
                    independent_preserved=m.get("independent") == 1,
                    other_ban_preserved=m.get("ban.0.2") is not None, digest=m.audit()["digest"])


def run(out, emit):
    counts = Counter()
    blocks = []
    for i, p, h in projects("IV"):
        validate(p, h)
        if i % 8 == 0:
            blocks.append(set())
        blocks[-1].add(tuple(h["shifts"][k] for k in ("rule", "frequency", "price")))
        counts["projects"] += 1
        counts["external_tasks"] += 8 * 128
        if i < 16:
            result = replay(p, h)
            counts.update(result)
            emit(dict(i=i, result=result))
    assert len(blocks) == 48 and all(len(block) == 8 for block in blocks)
    official = ac.controls(out)
    for mode in ("RULES", "FULL"):
        for name in ("conflict", "false-last", "return"):
            events = official["runs"][mode]["cases"][name]["events"]
            assert any(row.get("restored", {}).get("dependencies", {}).get("audit.0.12") for row in events)
            counts["fresh_controls"] += 1
        counterexample = aged_receipt(out, mode)
        emit(counterexample)
        counts["old_reissued_accepted"] += counterexample["released"]
    return counts
