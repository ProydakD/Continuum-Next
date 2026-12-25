"""Проверка хронологии II и дополнительное выравнивание полезных байтов III."""
from collections import Counter
import gzip
import json
from pathlib import Path
import sys

assert len(sys.argv) == 2
sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import ROOT, F, check, lock, blind, line, trial, projects, save
from experiments.continuum3_v4.memory import Memory
from experiments.continuum3_v4.trajectory import _rebuild
from experiments.continuum3_v4.trajectory_engine import run_step


def sequence():
    plan = json.loads(check(F / "pilot/plan.json", lock["plan_file"]))
    slots = [slot["sha256"] for slot in plan["slots"]]
    timestamps = []
    first, mirror = {}, {}
    by_key = {a["sha256"]: a for a in plan["assignments"]}
    for digest in slots:
        a = by_key[digest]
        name = digest + ".json"
        receipt = json.loads(check(F / "pilot/receipts" / name, blind["pilot"]["receipts"][name]))
        timestamps.append((receipt["utc"], receipt["created_at"]))
        first.setdefault(a["project"], a["branch"])
        if a["branch"] in ("TXT", "FULL"):
            mirror.setdefault(a["project"], a["mirror"])
    assert all(x < y and a < b for (x, a), (y, b) in zip(timestamps, timestamps[1:]))
    return dict(first=Counter(first.values()), first_TXT_or_FULL=Counter(mirror.values()),
                strictly_ordered=len(timestamps))


def equal_raw(folder):
    i, public, private = next(projects("III"))
    assert i == 0
    rows = [r for r in map(json.loads, gzip.decompress(trial("III", i, "decisions.jsonl.gz")).splitlines())
            if r["series"] == "prefix"]
    slots = {step: dict(step=step, task=r["input"]["task"], checks=r["checks"]) for step, r in enumerate(rows, 1)}
    assert len(line(slots[1])) == len(line(slots[19])) == 253
    assert not any(t["scope"] == slots[19]["task"]["scope"]
                   for tests in public["snapshots"].values() for t in tests)
    results = {}
    for skip in (None, 1, 19):
        # Передаём в новый Store только оставшиеся наблюдения и полный поток прав.
        stream = [dict(task=row["input"]["task"], claim=row["input"]["claim"],
                       checks=row["checks"] if step != skip else []) for step, row in enumerate(rows, 1)]
        with Memory(folder / str(skip), "FULL", batch_size=32) as m:
            receipt = _rebuild(m, stream, "FULL")
            m.restart()
            if skip:
                key = slots[skip]["task"]["scope"]
                for prefix in ("iii:fact:", "iii:rule:"):
                    active = m.record(prefix + key)
                    if skip == 1:
                        assert active is None
                    else:
                        # Объект шума снова измерен в 158…403, восстановления удалённого ID нет.
                        assert active["metadata"]["id"] == slots[403]["task"]["id"]
                        assert active["metadata"]["id"] != slots[skip]["task"]["id"]
            outcome = []
            for j, t in enumerate(public["snapshots"]["512"]):
                observed = run_step(m, t, private["snapshots"]["512"][j], frozen=True)
                assert observed["judge"]["solved"] and not observed["updates"]
                outcome.append(observed["judge"]["cost"])
            results[str(skip)] = dict(costs=outcome, raw=receipt["source_payload_bytes"],
                                      padded=receipt["source_bytes"])
    assert results["None"]["costs"] == results["19"]["costs"]
    assert results["None"]["raw"] - results["19"]["raw"] == 253
    assert results["1"]["raw"] == results["19"]["raw"]
    return results


if __name__ == "__main__":
    folder = ROOT / "extras2"
    folder.mkdir(exist_ok=False)
    results = {"II": sequence(), "III": equal_raw(folder)}
    save(folder / "checks.json", results)
    print(line(results))
