"""Фиксация, запуск, продолжение и аудит программного отбора без сети."""
from __future__ import annotations

import argparse
from pathlib import Path
import re
from time import perf_counter

from . import metrics, trial
from .executor import validate
from .protocol import HERE, digest, encode, fingerprint, generate, load, require, save, schedule, versions

SPLITS = {"open": 4, "selection": 24, "final": 48}
BASE = "base"
CANDIDATES = HERE / "candidates"
GATE = dict(min_gain=0.10, max_stale=0, min_e_gain=0, max_finalists=2,
            metric="full-cycle grounded C; no loss in E, retained, recovery or selective change",
            cost="measurements, redundant probes, reader inferences, public evaluations, traced lines, source bytes")


def source(name):
    if name == BASE:
        return None
    require(re.fullmatch(r"m[0-9]{2}", name), "unknown candidate name")
    return CANDIDATES / f"{name}.py"


def manifest(split, salt, names):
    paths = [source(name) for name in names]
    for path in paths:
        validate(path)
    require(len(names) == len(set(names)) and BASE not in names, "duplicate participant")
    require(split != "final" or len(names) <= GATE["max_finalists"], "too many finalists")
    plan = versions("worker", "executor", "trial", "metrics", "contest")
    return dict(plan, split=split, salt=salt, gate=GATE, participants=names, plugins=fingerprint(paths),
                worlds=schedule(split, salt, SPLITS[split]))


def prepare(folder, split, salt, names):
    plan = manifest(split, salt, names)
    folder.mkdir(parents=True, exist_ok=False)
    save(folder / "plan.json", plan)
    return digest(plan)


def _entry(path, expected, create, audit):
    if not path.exists():
        require(not audit, f"incomplete series: {path.name}")
        result = create()
        save(path, dict(**expected, result=result, checksum=digest([expected, result])))
    row = load(path)
    require(row == dict(**expected, result=row["result"], checksum=digest([expected, row["result"]])),
            f"artifact drift: {path.name}")
    return row["result"]


def _gate(candidate, baseline):
    n = baseline["n"]
    reasons = []
    if candidate["bad_operations"] or candidate["path"]["skipped"]:
        reasons.append("invalid operation")
    if candidate["own"]["stale"] or candidate["own"]["recovery_stale"] or candidate["fixed"]["stale"]:
        reasons.append("unsafe change")
    if not candidate["ablation_ok"]:
        reasons.append("disabled mechanism changed output")
    if candidate["own"]["goals"]["C"] - baseline["own"]["goals"]["C"] < n * GATE["min_gain"]:
        reasons.append("gain below threshold")
    for arm in ("E", "transfer", "neighbor", "recovery"):
        if candidate["own"]["goals"][arm] < baseline["own"]["goals"][arm]:
            reasons.append(f"regression in {arm}")
    if candidate["retained"] < baseline["retained"] or candidate["changed"] < baseline["changed"]:
        reasons.append("loss after change")
    if any(candidate["fixed"]["goals"][k] < baseline["fixed"]["goals"][k] for k in ("C", "E", "transfer")):
        reasons.append("fixed publication regression")
    return reasons


def rank(row):
    return (-row["own"]["goals"]["C"], -row["retained"], -row["changed"], -row["own"]["goals"]["recovery"],
            *[row["path"][k] for k in ("measurements", "redundant", "checks", "evaluations", "lines")],
            row["source_bytes"])


def execute(folder: Path, command: str, *, stop_after=None):
    plan = load(folder / "plan.json")
    require(plan == manifest(plan["split"], plan["salt"], plan["participants"]), "protocol drift")
    audit = command == "audit"
    existing = list(folder.glob("w*.json.gz"))
    require(command != "run" or not existing, "series started; use resume")
    fingerprint_plan = digest(plan)
    names = [BASE, *plan["participants"]]
    all_rows = {name: [] for name in names}
    off_rows = {name: [] for name in names[1:]}
    errors = {name: [] for name in names}
    signatures = {name: [] for name in names}
    expected_files = set()
    for i, spec in enumerate(plan["worlds"]):
        def read(name, fn):
            path = folder / f"w{i:03}-{name}.json.gz"
            expected_files.add(path.name)
            return _entry(path, dict(plan=fingerprint_plan, world=i, variant=name), fn, audit)

        world = generate(spec)
        fixed = read("shared", lambda: trial.reference(spec))
        trial.audit_trace(world, fixed)
        for name in names:
            for enabled in ([True, False] if name != BASE else [True]):
                label = name if enabled else name + "-off"

                def run():
                    try:
                        return trial.run(spec, fixed, source(name), enabled)
                    except (BrokenPipeError, OSError, ValueError) as error:
                        # Дрейф журнала и ошибки измерителя останавливают серию, не участника.
                        if name == BASE or not str(error).startswith("worker failed:"):
                            raise
                        return dict(failure=str(error))

                result = read(label, run)
                if "failure" in result:
                    errors[name].append(dict(world=i, variant=label, failure=result["failure"]))
                    continue
                trial.audit_result(world, spec, result, fixed)
                target = all_rows if enabled else off_rows
                target[name].append(result)
                if enabled:
                    signatures[name].append(trial.signature(result))
        if stop_after == i + 1 and not audit:
            return dict(incomplete=True, worlds=i + 1)
    require({p.name for p in folder.glob("w*.json.gz")} == expected_files, "extra world record")
    table = {}
    base = all_rows[BASE]
    for name in names:
        if errors[name]:
            table[name] = dict(excluded=["worker error"], errors=errors[name], completed=len(all_rows[name]))
            continue
        rows = all_rows[name]
        summary = metrics.summarize(rows)
        summary.update(signature=digest(signatures[name]),
                       source_bytes=(source(name) or HERE / "public.py").stat().st_size)
        if name != BASE:
            disabled = off_rows[name]
            summary.update(ablation_ok=[trial.signature(r) for r in disabled] == signatures[BASE],
                           disabled=metrics.summarize(disabled),
                           vs_base=metrics.paired(*[[r["own"]["readings"]["C"]["score"]["goal_ok"] for r in group]
                                                    for group in (rows, base)]))
            summary["excluded"] = _gate(summary, table[BASE])
        table[name] = summary
    eligible = [name for name in names[1:] if not table[name]["excluded"]]
    order = sorted(eligible, key=lambda n: (rank(table[n]), n))
    result = dict(plan=fingerprint_plan, split=plan["split"], summary=table, eligible=order,
                  best=order[0] if order else BASE, api_calls=0, records=len(expected_files))
    path = folder / "result.json"
    if path.exists() or audit:
        require(path.exists() and encode(load(path)) == encode(result), "summary incomplete or changed")
    else:
        save(path, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["prepare", "run", "resume", "audit"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--split", choices=SPLITS, default="open")
    parser.add_argument("--salt")
    parser.add_argument("--candidates", nargs="*", default=[])
    parser.add_argument("--stop-after", type=int)
    args = parser.parse_args()
    start = perf_counter()
    if args.command == "prepare":
        require(args.salt, "supply the precommitted split salt")
        print(prepare(args.folder, args.split, args.salt, args.candidates))
        return
    result = execute(args.folder, args.command, stop_after=args.stop_after)
    print(encode({k: v for k, v in result.items() if k != "summary"}))
    for name, row in result.get("summary", {}).items():
        print(name, row.get("signature"), row.get("excluded", []))
    print("seconds", round(perf_counter() - start, 2))


if __name__ == "__main__":
    main()
