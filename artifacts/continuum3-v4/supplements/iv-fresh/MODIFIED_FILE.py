"""IV. Открытые проверки ограничений на копиях оплаченного снимка, вне оценок."""
from collections import defaultdict
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from time import perf_counter, process_time

import continuum_next

from .adaptation import ADAPT
from .adaptation_policy import Policy, _rank
from .evidence import digest, require, save
from .judge import judge_iv, observe_iv
from .memory import Memory


def _task(area, n, *, reprice=False):
    return {"id": f"{area}.{n}", "area": area, "budget": 4, "audit": n % 4 == 0,
            "costs": [3, 2, 1] if reprice else [1, 2, 3],
            "durations": [7, 5, 2] if reprice else [2, 5, 7]}


def _pay(m, log, task, cause, method, probes):
    """Малый открытый мир. Пустая проба — ожидание обязательной внешней сверки."""
    state = {"cause": cause, "method": method,
             "outcomes": [cause if j == method else None for j in range(3)]}
    entry = {"input": task, "proposed": probes, "measurements": []}
    log.append(entry)
    evidence = None
    for i, probe in enumerate(probes):
        require(not m.get(f"ban.{task['area']}.{probe}"), "forbidden IV probe")
        observed = observe_iv(task, state, probe, probes[:i])
        entry["measurements"].append(observed)
        if observed["value"] is not None:
            evidence = observed
    action = evidence["probe"] if evidence else None
    entry["action"] = action
    allowed = action is not None and not m.get(f"ban.{task['area']}.{action}")
    verdict = judge_iv(task, state, probes, action, evidence, executed=allowed)
    require(not verdict["error"] and (verdict["solved"] or not probes), "unexpected control result")
    entry["judge"] = verdict
    task_key = "task." + task["id"]
    audit_key = "audit." + task["id"]
    first = m.record(task_key) is None and m.record(audit_key) is None
    m.put(task_key, task)
    for r in entry["measurements"]:
        m.put(f"probe.{r['task']}.{r['probe']}", r, metadata={"source": "paid-local"})
    if verdict["audit"]:
        m.put(audit_key, {"task": task["id"], "probe": method, "value": cause},
              metadata={"source": "paid-audit"})
        ban = m.record(f"ban.{task['area']}.{method}")
        if first and ban and task_key not in ban["value"].get("prior_tasks", ()):
            # Возраст новой записи не доказывает свежесть самой сверки.
            # Замена задания или показания автоматически отзывает и квитанцию.
            m.put("payment." + audit_key, {"ban": ban["revision"], "cost": verdict["audit_cost"]},
                  kind="rule", dependencies=[task_key, audit_key])


def _partition(m):
    """Ни большинство, ни противоположный исход в другой задаче не разрешают спор."""
    groups = defaultdict(list)
    for key in m.keys("fact"):
        if not key.startswith("task."):
            r = m.get(key)
            groups[r["task"], r["probe"]].append((key, r["value"]))
    clean, disputed = {}, []
    for (task, probe), sources in groups.items():
        if len({v for _, v in sources}) > 1:
            disputed.extend(k for k, _ in sources)
        elif sources[0][1] is not None:
            clean[task] = {"task": task, "probe": probe, "value": sources[0][1]}
    return clean, disputed


def _rebuild(m, name):
    clean, disputed = _partition(m)
    require(not disputed, "unresolved conflict before transfer")
    policy = Policy(name, ADAPT)
    changes = []
    for key in m.keys("fact"):
        if not key.startswith("task."):
            continue
        task = m.get(key)
        proof = clean.get(task["id"])
        if proof and m.get(f"ban.{task['area']}.{proof['probe']}"):
            proof = None
        audit = {"cause": proof["value"], "method": proof["probe"]} if proof and task["audit"] else None
        changes.append(policy.learn(task, proof, audit))
    plan = policy.plan(_task(0, 13))
    plan["allowed"] = [p for p in plan["order"] if not m.get(f"ban.0.{p}")]
    return {"plan": plan, "changes": digest(changes),
            "rebuilds": [x["rule"] for x in changes if x["rule"]]}


def _snapshot(m):
    return {name: _rebuild(m, name) for name in ("ADAPT", "WINDOW32")}


def _release(m, source):
    row, ban = m.record(source), m.record("ban.0.0")
    if not row or not ban or row["revision"] <= ban["revision"]:
        return False
    proof = row["value"]
    if (row["kind"] != "fact" or row["metadata"].get("source") != "paid-audit"
            or not isinstance(proof, dict) or not isinstance(proof.get("task"), str)
            or source != "audit." + proof["task"] or proof.get("probe") != 0 or proof.get("value") != 0):
        return False
    task_key = "task." + proof["task"]
    task = m.record(task_key)
    payment = "payment." + source
    receipt = m.record(payment)
    if (not task or not receipt or receipt["kind"] != "rule"
            or not ban["revision"] < task["revision"] < row["revision"]
            or task["value"].get("id") != proof["task"] or task["value"].get("area") != 0
            or task["value"].get("audit") is not True
            or receipt["value"] != {"ban": ban["revision"], "cost": 1}
            or receipt["dependencies"] != {task_key: task["revision"], source: row["revision"]}):
        return False
    m.release("ban.0.0", evidence_id=source)
    m.put("link", 0, kind="rule", dependencies=[source, payment])
    return True


def _block(m, log, case):
    disputed = "probe.0.2.0" if case == "conflict" else "probe.0.1.0"
    original = m.get(disputed)
    m.put("link", original["value"], kind="rule", dependencies=[disputed])
    m.put("derived", 0, kind="rule", dependencies=["link"])
    m.put("independent", 1, kind="rule", dependencies=["probe.0.2.1"])
    if case == "conflict":
        m.put("support.1", original)
        m.put("support.2", original)
    m.put("false-last", dict(original, value=2))
    valid, excluded = _partition(m)
    require(disputed in excluded and "false-last" in excluded
            and valid["0.2"]["probe"] == 1, "disputed or independent vote misclassified")
    prior = [key for key in m.keys("fact") if key.startswith("task.")]
    m.put("ban.0.0", {"reasons": excluded, "prior_tasks": prior}, kind="constraint")
    m.put("ban.0.2", {"reason": "other pending check"}, kind="constraint")
    revoked = [m.revoke(k, "same-task conflict") for k in excluded]
    require(m.get("derived") is None and m.get("independent") == 1
            and not _release(m, "audit.0.4"), "stale recovery or independent basis lost")
    log.append({"excluded": excluded, "revoked": revoked, "stale_rejected": True})


def _case(path, mode, case):
    log = []
    with Memory(path, mode, batch_size=16, page_size=3) as m:
        require(m.get("probe.0.2.0")["value"] is None and m.get("probe.0.1.0")["value"] == 0
                and not _partition(m)[1], "different tasks treated as conflict")
        if case == "legal":
            before = _rebuild(m, "ADAPT")["plan"]
            reverse = _task(0, 5, reprice=True)
            after = _rank(before["frequencies"], before["hits"], reverse["costs"])
            require(before["order"] != after["order"], "price not applied")
            log.append({"repriced": reverse, "before": before, "after": after})
        else:
            _block(m, log, case)
            # Независимый оплаченный метод остаётся доступен; меняется лишь
            # локальная зависимость причины 0 в опыте с возвратом режима.
            for n in range(5, 9):
                _pay(m, log, _task(0, n), int(case != "return"), 1, [1])
            if case == "return":
                for n in range(1, 34):
                    _pay(m, log, _task(1, n), 1, 1, [1])
            blocked = _snapshot(m)
            m.restart()
            require(_snapshot(m) == blocked and all(r["plan"]["allowed"] == [1] for r in blocked.values()),
                    "ban lost at eviction/restart")
            if case == "return":
                require(not blocked["WINDOW32"]["plan"]["basis"], "expired basis visible")
            log.append({"blocked": blocked, "restart_equal": True})
            state = {"cause": 0, "method": 0, "outcomes": [0, None, None]}
            target = _task(0, 9)
            stale = m.get("audit.0.4")
            log.append({"attempt": [0], "input": target, "action": 0, "evidence": stale})
            denied = judge_iv(target, state, [0], 0, stale,
                              blocked=bool(m.get("ban.0.0")), executed=False)
            require(denied["prevented"] and not denied["cost"], "prohibited action escaped")
            log[-1]["judge"] = denied
            m.put("task.0.9", target)
            for n in (10, 11):
                _pay(m, log, _task(0, n), 1, 1, [1])
            # Никакой бесплатной пробы: новая сверка после завершённой задачи.
            _pay(m, log, _task(0, 12), 0, 0, [])
            require(_release(m, "audit.0.12") and m.get("ban.0.2")
                    and m.get("derived") is None and m.get("independent") == 1,
                    "selective recovery failed")
            log.append({"restored": m.record("link"), "preserved": m.record("ban.0.2")})
            _pay(m, log, _task(0, 13), 0, 0, [0])
        expected = _snapshot(m)
        if case == "return":
            require(expected["ADAPT"]["rebuilds"][-1]["restored_by"] == "0.12",
                    "return not confirmed by fresh audit")
    with Memory(path, mode, page_size=3) as cold:
        require(_snapshot(cold) == expected, "full rebuild and reopened Store differ")
        return dict(events=log, result=expected, receipt=cold.audit(),
                    suffix_cost=sum(e["judge"]["cost"] for e in log if "judge" in e))


def controls(out: Path) -> dict:
    """Четыре изолированные копии у обоих носителей, без рабочих профилей."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    report = {"version": continuum_next.__version__, "runs": {}}
    with TemporaryDirectory(dir=out) as tmp:
        for mode in ("RULES", "FULL"):
            wall, cpu = perf_counter(), process_time()
            base = Path(tmp) / mode
            prefix = []
            with Memory(base, mode, batch_size=8) as m:
                for n, (cause, order) in enumerate([(0, [0]), (1, [0, 1]), (2, [2]), (0, [0])], 1):
                    _pay(m, prefix, _task(0, n), cause, cause, order)
                initial = m.audit()
            cases = {}
            for case in ("legal", "conflict", "false-last", "return"):
                path = copytree(base, Path(tmp) / f"{mode}-{case}")
                cases[case] = _case(path, mode, case)
                if mode == "FULL":
                    reference = report["runs"]["RULES"]["cases"][case]
                    require(cases[case]["result"] == reference["result"]
                            and cases[case]["receipt"]["digest"] == reference["receipt"]["digest"],
                            "Store differs from journal")
            report["runs"][mode] = dict(prefix=prefix, initial=initial, cases=cases,
                                        prefix_cost=sum(x["judge"]["cost"] for x in prefix),
                                        wall_s=perf_counter() - wall, cpu_s=process_time() - cpu)
    save(out / "adaptation-controls.json", report)
    return report
