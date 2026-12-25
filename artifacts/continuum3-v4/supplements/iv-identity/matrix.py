"""Заново получаем наблюдения; не читаем финальную выборку или старые итоги."""
import json
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path.cwd()))

from experiments.continuum3_v4.adaptation_controls import Memory, _block, _pay, _release, _snapshot, _task


def check(ok, why):
    if not ok:
        raise AssertionError(why)


def withdraw(m):
    for key in ("audit.0.4", "probe.0.4.0", "task.0.4"):
        check(key in m.revoke(key, "retire paid assignment"), "failure to retire")
    m.restart()


def create_prefix(path, mode, pause, fresh, timing="keep"):
    paid = []
    with Memory(path, mode, batch_size=16, page_size=3) as m:
        for index, (cause, probes) in enumerate(((0, [0]), (1, [0, 1]), (2, [2]), (0, [0])), 1):
            _pay(m, paid, _task(0, index), cause, cause, probes)
        if timing == "before":
            withdraw(m)
        _block(m, paid, "conflict" if pause == 33 else "false-last")
        if timing == "after":
            withdraw(m)
        for index in range(5, 9):
            _pay(m, paid, _task(0, index), int(pause != 33), 1, [1])
        for index in range(1, pause + 1):
            _pay(m, paid, _task(1, index, reprice=index % 5 == 0), 1, 1, [1])
        old = _snapshot(m)
        m.restart()
        check(_snapshot(m) == old and not old["WINDOW32"]["plan"]["basis"], "restart or eviction")
        check(all(p["plan"]["allowed"] == [1] for p in old.values()), "unblocked after pause")
        for index in range(9, fresh):
            _pay(m, paid, _task(0, index), 1, 1, [1])
    return sum(e["judge"]["cost"] for e in paid if "judge" in e)


def attempt(path, mode, case, fresh):
    log = []
    with Memory(path, mode, batch_size=16, page_size=3) as m:
        old = m.get("audit.0.4")
        source = "audit.0.4"
        if case in {"reissue", "alias", "reissue_task", "rename"}:
            if case == "alias":
                source += "-copy"
            if case == "reissue_task":
                m.put("task.0.4", _task(0, 4))
            if case == "rename":
                source = f"audit.0.{fresh}"
                m.put(f"task.0.{fresh}", _task(0, fresh))
                old["task"] = f"0.{fresh}"
            m.put(source, old, metadata={"source": "paid-audit"})
        elif case in ("pay_same_id", "retired_before", "retired_after"):
            _pay(m, log, _task(0, 4), 0, 0, [])
        elif case in {"fresh", "replace_audit", "replace_task", "wrong_method", "wrong_area"}:
            area = int(case == "wrong_area")
            method = int(case == "wrong_method")
            task = _task(area, fresh if not area else fresh + 48)
            source = "audit." + task["id"]
            _pay(m, log, task, 0, method, [])
            if case == "replace_task":
                m.put("task." + task["id"], task)
            if case == "replace_audit":
                m.put(source, m.get(source), metadata={"source": "paid-audit"})
        elif case != "untouched":
            raise ValueError(case)
        m.restart()
        before = m.record(source)["revision"]
        ban = m.record("ban.0.0")["revision"]
        granted = _release(m, source)
        check(bool(m.get("ban.0.0")) != granted, "permission not applied")
        check(bool(m.get("ban.0.2")) and m.get("independent") == 1 and m.get("derived") is None,
              "loss of unrelated fact or restriction")
        check((m.record("link") is not None) == granted, "wrong link")
        after = _snapshot(m)
        check(not _release(m, source) if granted else m.get("ban.0.0") is not None, "grant twice")
    with Memory(path, mode, page_size=3) as rebuilt:
        check(_snapshot(rebuilt) == after, "cold restart disagrees")
        check(bool(rebuilt.get("ban.0.0")) != granted, "cold restart lost permission")
    return dict(case=case, source=source, source_revision=before, block=ban, granted=granted,
                expected=case == "fresh", charged=sum(e["judge"]["cost"] for e in log),
                new_audit=len(log), restart=True, independent=True)


def main():
    plan = json.loads((Path(__file__).parent / "plan.json").read_bytes())
    rows, failures = [], 0
    cases = ("untouched", "reissue", "alias", "reissue_task", "rename", "pay_same_id",
             "replace_audit", "replace_task", "wrong_method", "wrong_area", "fresh", "retired_before", "retired_after")
    for mode in plan["modes"]:
        for pause, fresh in zip(plan["steps"], plan["new_id"], strict=True):
            with tempfile.TemporaryDirectory() as scratch:
                base = Path(scratch) / "prefix"
                cost = create_prefix(base, mode, pause, fresh)
                for case in cases:
                    if case.startswith("retired_"):
                        dest = Path(scratch) / case
                        cost = create_prefix(dest, mode, pause, fresh, case.split("_")[-1])
                    else:
                        dest = shutil.copytree(base, Path(scratch) / case)
                    outcome = attempt(dest, mode, case, fresh)
                    failures += int(outcome["granted"] != outcome["expected"])
                    rows.append(dict(mode=mode, pause=pause, fresh_id=fresh,
                                     prefix_cost_once=cost if case == cases[0] or case.startswith("retired_") else 0, **outcome))
    print(json.dumps(dict(cases=rows, failures=failures, passed=len(rows)-failures),
                     ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
