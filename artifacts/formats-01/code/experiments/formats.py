"""Сравнение представлений для маршрутизации сборок. Сеть только с явным --live."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import time

from continuum_next import Store
from continuum_next.ledger import canonical
from . import pilot
from .formats_data import (ARMS, DESIGNS, GROUPS, PHASES, decode, encode, facts, measure,
                           solve, validate_design, world)
from .formats_trials import FIELDS, LIMITS, PROMPTS, Journal, Trials, check, natural, same

VERSION = "build-routes/1"
CODE = ("experiments/__init__.py", "experiments/formats.py", "experiments/formats_data.py", "experiments/formats_trials.py",
        "experiments/pilot.py", "experiments/dispatch.py", "continuum_next/__init__.py",
        "continuum_next/ledger.py", "continuum_next/store.py", "continuum_next/streams.py",
        "continuum_next/freshness.py", "continuum_next/planning.py")
CRITERIA = [
    "maximize corrected exact route and citations", "maximize both phases exact",
    "maximize initial exact", "maximize retained exact source IDs minus extra IDs",
    "minimize total input + output tokens including design and writing",
    "minimize total published UTF-8 bytes", "lexicographic arm",
]


def digest(value) -> str:
    return sha256(canonical(value).encode()).hexdigest()


def snapshot(folder: Path, replay: bool) -> dict:
    hashes = {}
    for name in CODE:
        target = folder / "code" / name
        if not replay:
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(Path(__file__).resolve().parents[1] / name, target)
        hashes[name] = sha256(target.read_bytes()).hexdigest()
    return hashes


def tally(trials: list[dict]) -> dict:
    return {"attempts": len(trials), "unknown_usage": sum("output_tokens" not in t for t in trials),
            **{key: sum(t.get(key, 0) for t in trials) for key in ("input_tokens", "output_tokens", "ns")}}


def compare(scores: list[dict], trials: list[dict], cases: list[dict], *, design: bool) -> dict:
    ids = {w["id"] for w in cases}
    result = {}
    for arm in ARMS:
        measurements = [s for s in scores if s["arm"] == arm and s["case"] in ids]
        if not measurements:
            continue
        calls = [t for t in trials if t["arm"] == arm and (t["case"] in ids or design and t["role"] == "design")]
        total = tally(calls)
        counts = {}
        paired = ids.copy()
        for phase in PHASES:
            batch = [s for s in measurements if s["phase"] == phase]
            paired &= {s["case"] for s in batch if s["exact"]}
            counts[phase] = {k: sum(s[k] for s in batch) for k in ("route", "citations", "exact")}
            if phase == "corrected":
                counts[phase]["old_selection"] = sum(s["old_selection"] for s in batch)
        result[arm] = {
            "worlds": len(ids), **counts, "paired_exact": len(paired),
            **{k: sum(s[k] for s in measurements)
               for k in ("sources", "retained", "extra", "bytes", "local_ns")},
            "roundtrips": None if arm == "memo" else sum(s["roundtrip"] for s in measurements),
            "control_exact": None if arm == "memo" else sum(s["control_exact"] for s in measurements),
            "tokens": total["input_tokens"] + total["output_tokens"],
            "cost": {role: tally([t for t in calls if t["role"] == role]) for role in PROMPTS},
        }
    return result


def choose(train: dict) -> str:
    check(set(train) == set(ARMS), "missing train arm")

    def key(arm: str) -> tuple:
        score = train[arm]
        check(score["worlds"] == 4, "wrong train size")
        return (-score["corrected"]["exact"], -score["paired_exact"], -score["initial"]["exact"],
                score["extra"] - score["retained"], score["tokens"], score["bytes"], arm)

    return min(ARMS, key=key)


def plan_for(live: bool, parent: dict | None, case: int, hashes: dict, python: str) -> dict:
    check(type(live) is bool, "invalid mode")
    if parent is None:
        check(case == 0, "case requires --apply")
        cases = [world(i) for i in range(10)]
        arms = list(ARMS)
        calls = 121
    else:
        check(parent["version"] == VERSION and (not live or parent["live"] is True), "invalid base run")
        validate_design(parent["design"])
        check(parent["winner"] == choose(parent["train"]), "invalid frozen choice")
        cases = [world(case, application=True)]
        arms = [parent["winner"]]
        calls = 4 if arms == ["memo"] else 2
    return {"version": VERSION, "live": live, "application": parent, "application_case": case,
            "python": python, "hashes": hashes, "model": pilot.SECOND_READER, "effort": "low",
            "arms": arms, "planned_trials": calls, "max_calls": calls if live else 0,
            "limits": LIMITS, "instructions": PROMPTS, "output_fields": FIELDS, "choices": DESIGNS,
            "stop": "first technical error, no retry or replacement; incomplete runs cannot select",
            "selection_train_only": CRITERIA, "cases": cases}


def artifact(folder: Path, name: str, expected: dict, replay: bool) -> dict:
    path = folder / name
    if not replay:
        pilot.write_json(path, expected)
    stored = json.loads(path.read_bytes())
    same(stored, expected, "mismatch " + name)
    return stored


def publish(store: Store, case: dict, phase: str, task_id: str | None, replay: bool) -> tuple[str, dict]:
    title = "Build " + str(case["id"])
    revision = 3 if phase == "initial" else 5
    entries = case[phase]["entries"]
    if not replay:
        if task_id is None:
            task_id = store.create_task(title, "Route a build", "Gather checks")["id"]
        store.claim_task(task_id, expected_revision=revision - 2)
        store.checkpoint_task(task_id, "Route a build", phase, expected_revision=revision - 1, entries=entries)
    packet = store.handoff(task_id, revision=revision)
    history = store.changes(task_id=task_id)["events"]
    event = history[revision - 1]
    check(packet["task"]["title"] == title and event["action"] == "checkpointed"
          and event["payload"]["result"] == phase, "wrong checkpoint")
    same(event["payload"]["entries"], entries, "published evidence")
    return task_id, packet


class Panel:
    def __init__(self, folder: Path, plan: dict, store: Store, replay: bool):
        self.folder, self.plan, self.store, self.replay = folder, plan, store, replay
        self.trials = Trials(folder / "trials.jsonl", replay, plan["live"])
        self.views = Journal(folder / "views.jsonl", replay)
        self.scores = Journal(folder / "scores.jsonl", replay)
        self.created = []
        if replay:
            events = store.changes(limit=100)["events"]
            self.created = [e["task_id"] for e in events if e["action"] == "created"]
            check(len(self.created) == len(plan["cases"]), "wrong case count")

    def evaluate(self, case: dict, design: dict, task_id: str | None) -> None:
        previous = None
        for phase in PHASES:
            task_id, packet = publish(self.store, case, phase, task_id, self.replay)
            rows, stage = facts(packet), case[phase]
            context = {"case": case["id"], "phase": phase}
            for arm in stage["order"]:
                if arm not in self.plan["arms"]:
                    continue
                if arm == "memo":
                    note = self.trials.call("write", arm, {"current": rows, "previous": previous}, **context)
                start = time.perf_counter_ns()
                view = note if arm == "memo" else encode(arm, rows, design)
                published = self.views.append({**context, "arm": arm, "head": packet["task"]["head"],
                                               "revision": packet["task"]["revision"], "record": view})
                record = published["record"]
                local_ns = time.perf_counter_ns() - start
                roundtrip = control = None
                if arm == "memo":
                    previous = record["memo"]
                else:
                    restored = decode(arm, record)
                    roundtrip = canonical(restored) == canonical(rows)
                    rules = record if arm == "rules" else encode("rules", restored, {})
                    control = solve(rules, stage["query"]) == stage["expected"]
                    check(roundtrip and control, "lossless control failed")
                payload = {"snapshot": record, "query": stage["query"]}
                answer = self.trials.call("read", arm, payload, **context)
                score = measure(record, rows, answer, stage["expected"])
                if phase == "corrected":
                    score["old_selection"] = answer["selected"] == case["initial"]["expected"]["selected"]
                stored = self.scores.append({**context, "arm": arm, **score, "roundtrip": roundtrip,
                                             "control_exact": control, "bytes": len(canonical(record).encode()),
                                             "local_ns": local_ns}, ("local_ns",))
                check(natural(stored["local_ns"]), "bad timing")

    def execute(self) -> dict:
        parent = self.plan["application"]
        cases = self.plan["cases"]
        if parent is None:
            design = self.trials.call("design", "table", {"field_groups": GROUPS, "choices": DESIGNS})
        else:
            design = parent["design"]
        logs = (self.trials, self.views, self.scores)
        report = {"mode": "live" if self.plan["live"] else "offline_transport",
                  "status": "complete", "version": VERSION, "design": design, "plan_sha256": digest(self.plan)}
        if parent is not None:
            report["winner"] = parent["winner"]
            report["parent_sha256"] = digest(parent)
        for i, case in enumerate(cases):
            self.evaluate(case, design, self.created[i] if self.replay else None)
            if not self.replay:
                print(case["split"], case["id"], "trials", len(self.trials.records), flush=True)
            if parent is None and i == 3:
                train = compare(self.scores.records, self.trials.records, cases[:4], design=True)
                frozen = {"version": VERSION, "live": self.plan["live"], "plan_sha256": digest(self.plan),
                          "design": design, "train": train, "winner": choose(train),
                          "prefix_sha256": {log.path.name: digest(log.records) for log in logs}}
                # Публикация решения до первой записи и первого чтения holdout.
                freeze = artifact(self.folder, "freeze.json", frozen, self.replay)
                report.update(train=train, winner=freeze["winner"], freeze_sha256=digest(freeze))
        for log in logs:
            log.finish()
        check(len(self.trials.records) == self.plan["planned_trials"], "trial count")
        if parent is None:
            report["holdout"] = compare(self.scores.records, self.trials.records, cases[4:], design=False)
        report["all"] = compare(self.scores.records, self.trials.records, cases, design=parent is None)
        audit_result = self.store.audit()
        check(audit_result["tasks"] == len(cases) and audit_result["events"] == 5 * len(cases), "history size")
        report.update(audit=audit_result, model_calls=self.plan["max_calls"], usage=tally(self.trials.records),
                      logs_sha256={log.path.name: digest(log.records) for log in logs})
        return artifact(self.folder, "summary.json", report, self.replay)


def audit(folder: Path) -> dict:
    """Не импортируем архивный код и не открываем оригинал SQLite даже для чтения через SQLite."""
    plan = json.loads((folder / "plan.json").read_bytes())
    expected = plan_for(plan["live"], plan["application"], plan["application_case"],
                        snapshot(folder, True), plan["python"])
    same(plan, expected, "invalid plan")
    source = folder / "trial.sqlite3"
    wal = source.with_name(source.name + "-wal")
    check(not wal.exists() or wal.stat().st_size == 0, "archive has a WAL")
    with tempfile.TemporaryDirectory(prefix="formats-audit-") as tmp:
        path = Path(tmp) / "copy.sqlite3"
        shutil.copyfile(source, path)
        return Panel(folder, plan, Store(path, actor="audit"), True).execute()


def run(folder: Path, live: bool = False, *, apply: Path | None = None, case: int = 0) -> int:
    parent = None
    if apply is not None:
        report = audit(apply)
        parent = json.loads((apply / "freeze.json").read_bytes())
        check(report.get("freeze_sha256") == digest(parent), "unverified freeze")
    expected = plan_for(live, parent, case, {}, sys.version.split()[0])
    folder.mkdir(parents=True, exist_ok=False)
    expected["hashes"] = snapshot(folder, False)
    plan = artifact(folder, "plan.json", expected, False)
    try:
        panel = Panel(folder, plan, Store(folder / "trial.sqlite3", actor="publisher"), False)
        report = panel.execute()
    except (pilot.PilotError, ValueError) as error:
        path = folder / "trials.jsonl"
        rows = [json.loads(line) for line in path.read_bytes().splitlines()] if path.exists() else []
        report = {"status": "incomplete", "live": live, "error": str(error), "usage": tally(rows),
                  "model_calls": len(rows) if live else 0, "unattempted": plan["planned_trials"] - len(rows)}
        pilot.write_json(folder / "summary.json", report)
        print(canonical(report))
        return 1
    print(canonical({k: report[k] for k in ("status", "mode", "winner", "model_calls", "usage")}))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Сравнить пять представлений синтетического журнала сборки",
                                     allow_abbrev=False)
    parser.add_argument("--output", type=Path, help="новый каталог")
    parser.add_argument("--live", action="store_true", help="платно: до 121 вызова; с --apply до 4")
    parser.add_argument("--audit", type=Path, help="пересчитать завершённый опыт без сети")
    parser.add_argument("--apply", type=Path, help="перенести замороженный выбор на новый случай")
    parser.add_argument("--case", type=int, help="номер нового случая 0..9999")
    args = parser.parse_args()
    try:
        if args.audit:
            if args.live or args.output or args.apply or args.case is not None:
                parser.error("--audit must be used alone")
            report = audit(args.audit)
            print(canonical({"audit": report["audit"], "verified_trials": report["usage"]["attempts"],
                             "winner": report["winner"], "mode": report["mode"]}))
            return 0
        if not args.output or (args.case is not None and not args.apply):
            parser.error("--output required; --case requires --apply")
        return run(args.output, args.live, apply=args.apply, case=args.case or 0)
    except (ValueError, KeyError, TypeError, IndexError, OSError, RuntimeError, sqlite3.Error) as error:
        parser.exit(2, f"formats: {type(error).__name__}: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
