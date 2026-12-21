"""Четыре независимых чтения на ветвь. Без --live не нужны сеть, ключ и pilot-зависимости."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import tempfile
import time

from continuum_next import Store, __version__
from continuum_next.ledger import canonical, require_text
from . import pilot
from .relay_v2_cases import ARMS, BUILDS, FIELDS, MODELS, PROMPTS, cases


STAGES = "ABCD"
INPUT_BYTES = 24_576
TASK = {"title": "Synthetic release QA", "objective": "Review benchmarks", "next_step": "Map meters"}
NEXT = {"A": "Investigate audits", "B": "Review alternatives", "C": "Await release request"}


def plan(live: bool) -> dict:
    sources = ("relay_v2.py", "relay_v2_cases.py", "pilot.py")
    panel = cases()
    return {
        "name": "relay-v2", "mode": "live" if live else "fixture", "core": __version__,
        "code_sha256": {name: sha256(Path(__file__).with_name(name).read_bytes()).hexdigest() for name in sources},
        "cases": panel, "models": MODELS, "prompts": PROMPTS, "fields": FIELDS,
        "input_bytes_per_call": INPUT_BYTES, "output_tokens_per_call": pilot.LIMIT,
        "max_calls": len(panel) * len(ARMS) * len(STAGES) if live else 0,
        "stop": "First technical error stops the panel. No retries or replacements.",
        "primary": "D exact on all four fields per planned case; missing is not correct.",
        "secondary": "A graph, B challenge, C revision, all A-D, D fields, omissions, errors and usage. "
                     "Lists unordered, duplicates incorrect. Free prose not graded.",
    }


def request(arm: str, stage: str, prior: dict, new: dict) -> dict:
    model = MODELS[arm][STAGES.index(stage)]
    fields = FIELDS[stage]
    schema = {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}
    return {"model": model, "store": False,
            "reasoning": {"effort": "low" if model == pilot.SECOND_READER else "none"},
            "max_output_tokens": pilot.LIMIT, "instructions": PROMPTS[stage],
            "input": canonical({"previous_public_data": prior, "new_data": new}),
            "text": {"format": {"type": "json_schema", "strict": True, "name": "release_qa", "schema": schema}}}


def validate(stage: str, answer: dict) -> None:
    fields = FIELDS[stage]
    if not isinstance(answer, dict) or set(answer) != set(fields):
        raise pilot.PilotError("bad_fields")
    for key, field in fields.items():
        value = answer[key]
        if field["type"] == "array":
            allowed = field["items"]["enum"]
            if not isinstance(value, list) or len(value) > 16 or any(v not in allowed for v in value):
                raise pilot.PilotError("bad_list")
            if stage == "A" and len(set(value)) != len(value):
                raise pilot.PilotError("duplicate_dependency")
        elif "enum" in field:
            if value not in field["enum"]:
                raise pilot.PilotError("bad_choice")
        else:
            try:
                require_text(value, key, 3600 if key == "memo" else 500).encode("utf-8")
            except ValueError:
                raise pilot.PilotError("bad_text") from None


def publication(stage: str, new: dict, answer: dict) -> dict:
    """Модель задаёт связи и интерпретации. Первичные наблюдения копируются без пересказа."""
    entries = []
    result = answer["memo"].strip()
    if stage == "A":
        for group, records in new.items():
            for key, reading in records.items():
                meter = group == "certificates"
                entries.append({"kind": "claim", "id": key, "requires": [] if meter else answer[key],
                                "text": key + (" error <=3 ms" if meter else " benchmark reliable")})
                entries.append({"kind": "evidence", "id": "test-" + key, "claim": key,
                                "source": reading["source"], "stance": "supports", "text": canonical(reading)})
    else:
        # Один и тот же заголовок заметки во всех представлениях. Это оценка до нового заказа.
        result = "Usable: " + canonical(answer["usable"]) + "\n" + result
        entries.append({"kind": "evidence", "id": "audit-" + stage, "claim": answer["target"],
                        "stance": answer["stance"], "source": new["audit"]["source"],
                        "text": canonical(new["audit"] if stage == "B" else new)})
        if stage == "B":
            check = new["recheck"]
            entries.append({"kind": "attempt", "id": "recheck", "version": "v1",
                            "conditions": "bay=" + check["bay"], "text": "Independent meter recheck",
                            "hypotheses": [answer["target"]], "seconds": 2, "cost": 1,
                            "status": answer["attempt_status"], "result": check["outcome"],
                            "source": check["source"], "retry_when": "Repair bay " + check["bay"]})
    return {"entries": entries, "result": result, "next_step": NEXT[stage], "release": True}


def view(store: Store, task_id: str, arm: str, revision: int) -> dict:
    if revision == 1:
        return {}
    if arm == "journal":
        page = store.changes(task_id=task_id)
        if page["has_more"]:
            raise pilot.PilotError("incomplete_journal")
        return {"journal": [{k: e[k] for k in ("actor", "revision", "action", "payload")}
                            for e in page["events"] if e["revision"] <= revision]}
    packet = store.handoff(task_id, revision=revision)
    if arm == "memo":
        return {"memo": packet["task"]["result"]}
    return {**{k: packet[k] for k in ("claims", "evidence", "attempts")},
            "result": packet["task"]["result"], "next_step": packet["task"]["next_step"]}


def fixture(case: dict, stage: str) -> dict:
    answer = case["oracle"][stage]
    if stage == "D":
        return answer
    seen = {s: case["readings"][s] for s in STAGES[:STAGES.index(stage) + 1]}
    return {**answer, "memo": "Synthetic transport fixture: " + canonical(seen)}


def live_key() -> str:
    try:
        from dotenv import dotenv_values
        import httpx  # Проверка обеих зависимостей до учёта первого обращения.
    except ImportError:
        raise pilot.PilotError("missing_pilot_dependencies") from None
    try:
        key = dotenv_values(Path(".env"), encoding="utf-8-sig", interpolate=False).get("OPENAI_API_KEY")
    except (OSError, UnicodeError):
        raise pilot.PilotError("unreadable_key_file") from None
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise pilot.PilotError("invalid_or_missing_key")
    return key


def schedule(panel: list[dict]):
    for case in panel:
        for arm in case["order"]:
            for index, stage in enumerate(STAGES):
                yield case, arm, stage, 1 + 2 * index


def collect(folder: Path, protocol: dict) -> None:
    live = protocol["mode"] == "live"
    key = None
    with (folder / "trials.jsonl").open("x", encoding="utf-8", newline="\n") as log:
        for case, arm, stage, revision in schedule(protocol["cases"]):
            store = Store(folder / "relay.sqlite3", actor=stage)
            if stage == "A":
                task_id = store.create_task(**TASK)["id"]
            new = case["readings"][stage]
            body = request(arm, stage, view(store, task_id, arm, revision), new)
            record = {"case": case["case"], "arm": arm, "stage": stage, "task": task_id,
                      "revision": revision, "request": body, "called": False}
            before = time.monotonic()
            try:
                if len(canonical(body).encode()) > INPUT_BYTES:
                    raise pilot.PilotError("input_limit")
                if live:
                    if key is None:
                        key = live_key()
                    record["called"] = True
                    answer = pilot.ask(body, key, record)
                else:
                    answer = fixture(case, stage)
                validate(stage, answer)
                record["answer"] = answer
                if stage != "D":
                    store.claim_task(task_id, expected_revision=revision)
                    store.checkpoint_task(task_id, expected_revision=revision + 1, **publication(stage, new, answer))
            except pilot.PilotError as error:
                record["error"] = str(error)
            finally:
                record["ms"] = round((time.monotonic() - before) * 1000)
                log.write(canonical(record) + "\n")
                log.flush()
            if live:
                print(case["case"], arm, stage, record.get("error", "ok"), flush=True)
            if "error" in record:
                break


def published_fields(stage: str, checkpoint: dict) -> dict:
    """Оцениваем связи, контрпример и пересмотр из checkpoint, а не из ответа до записи."""
    entries = checkpoint["entries"]
    if stage == "A":
        return {row["id"]: row["requires"] for row in entries if row["kind"] == "claim" and row["id"] in BUILDS}
    headline = checkpoint["result"].split("\n", 1)[0].removeprefix("Usable: ")
    observed = {"target": entries[0]["claim"], "stance": entries[0]["stance"], "usable": json.loads(headline)}
    if stage == "B":
        observed["attempt_status"] = entries[1]["status"]
    return observed


def check(condition: bool, code: str) -> None:
    if not condition:
        raise pilot.PilotError(code)


def check_usage(record: dict, live: bool) -> None:
    failed = "error" in record
    called = record["called"]
    check(type(called) is bool and (called == live or (failed and not called)), "call_flag")
    check(type(record["ms"]) is int and record["ms"] >= 0, "elapsed")
    usage = {"input_tokens", "output_tokens", "model"}
    if not called or (failed and not usage.intersection(record)):
        check(usage.isdisjoint(record), "unexpected_usage")
        return
    check(usage <= record.keys(), "missing_usage")
    model = re.escape(record["request"]["model"])
    check(bool(re.fullmatch(model + r"(-\d{4}-\d{2}-\d{2})?", record["model"])), "model")
    for key in ("input_tokens", "output_tokens"):
        check(type(record[key]) is int and record[key] >= 0, "bad_usage")
    check(record["output_tokens"] <= pilot.LIMIT, "output_limit")


def decision_errors(case: dict, answer: dict) -> dict:
    expected = case["oracle"]["D"]
    actual_options = {answer["selected"], *answer["alternatives"]} - {"NONE"}
    feasible = {expected["selected"], *expected["alternatives"]} - {"NONE"}
    failed_bay = case["readings"]["B"]["recheck"]["bay"]
    return {
        "blocked_choice": answer["selected"] not in [*case["oracle"]["C"]["usable"], "NONE"],
        "omitted_options": len(feasible - actual_options),
        "wrong_source": answer["source"] != expected["source"],
        "unjustified_retry": answer["test"] == failed_bay and expected["test"] != failed_bay,
    }


def grade(store: Store, protocol: dict, trials: list[dict]) -> dict:
    live = protocol["mode"] == "live"
    tasks = set()
    event_count = 0
    scores = []
    scheduled = iter(schedule(protocol["cases"]))
    failure = None
    for record in trials:
        step = next(scheduled, None)
        check(step is not None and not failure, "unexpected_trial")
        case, arm, stage, revision = step
        identity = {"case": case["case"], "arm": arm, "stage": stage, "revision": revision}
        check(all(record[k] == v for k, v in identity.items()), "trial_order")
        if stage == "A":
            task_id = record["task"]
            check(task_id not in tasks, "reused_task")
            tasks.add(task_id)
            page = store.changes(task_id=task_id)
            history = page["events"]
            check(not page["has_more"] and history[0]["actor"] == "A" and history[0]["payload"] == TASK, "task")
            event_count += 1
        check(task_id == record["task"], "wrong_task")
        new = case["readings"][stage]
        body = request(arm, stage, view(store, task_id, arm, revision), new)
        check(canonical(record["request"]) == canonical(body), "public_input_mismatch")
        check_usage(record, live)
        over_limit = len(canonical(body).encode()) > INPUT_BYTES
        check(over_limit == (record.get("error") == "input_limit") and not (over_limit and record["called"]),
              "input_limit_mismatch")
        if "error" in record:
            failure = record["error"]
            check(isinstance(failure, str) and bool(failure) and "answer" not in record, "invalid_failure")
            break
        answer = record["answer"]
        validate(stage, answer)
        if not live:
            check(answer == fixture(case, stage), "fixture_mismatch")
        if stage != "D":
            check(len(history) >= revision + 2, "missing_checkpoint")
            lease, checkpoint = history[revision:revision + 2]
            check(lease["actor"] == checkpoint["actor"] == stage and lease["action"] == "claimed"
                  and checkpoint["action"] == "checkpointed", "publication_order")
            check(checkpoint["payload"] == publication(stage, new, answer), "publication_mismatch")
            event_count += 2
            observed = published_fields(stage, checkpoint["payload"])
        else:
            observed = answer
        expected = case["oracle"][stage]
        fields = {k: (sorted(observed[k]) if isinstance(value, list) else observed[k]) == value
                  for k, value in expected.items()}
        score = {**identity, "exact": all(fields.values()), "fields": fields}
        if stage == "D":
            score["mistakes"] = decision_errors(case, answer)
        scores.append(score)
    check(bool(failure) or next(scheduled, None) is None, "truncated_panel")
    integrity = store.audit()
    check(integrity["tasks"] == len(tasks) and integrity["events"] == event_count, "unrecorded_events")
    return summarize(protocol, trials, scores, failure, integrity)


def summarize(protocol: dict, trials: list[dict], scores: list[dict], failure: str | None, integrity: dict) -> dict:
    count = len(protocol["cases"])
    arms = {}
    outcomes = {}
    for arm in ARMS:
        rows = [r for r in trials if r["arm"] == arm]
        graded = [s for s in scores if s["arm"] == arm]
        final = [s for s in graded if s["stage"] == "D"]
        outcomes[arm] = {s["case"]: s["exact"] for s in final}
        correct = {(s["case"], s["stage"]) for s in graded if s["exact"]}
        arms[arm] = {
            "planned_cases": count, "D_completed": len(final), "D_missing": count - len(final),
            "exact": {stage: sum(s["exact"] for s in graded if s["stage"] == stage) for stage in STAGES},
            "all_stages_exact": sum(all((s["case"], stage) in correct for stage in STAGES) for s in final),
            "D_fields": {key: sum(s["fields"][key] for s in final) for key in FIELDS["D"]},
            "D_mistakes": {key: sum(s["mistakes"][key] for s in final) for key in
                           ("blocked_choice", "omitted_options", "wrong_source", "unjustified_retry")},
            "wrong_stages": len(graded) - len(correct), "missing_stages": count * len(STAGES) - len(graded),
            "errors": sum("error" in r for r in rows), "model_calls": sum(r["called"] for r in rows),
            "unknown_usage": sum(r["called"] and "input_tokens" not in r for r in rows),
            "request_bytes": sum(len(canonical(r["request"]).encode()) for r in rows if r["called"]),
            **{k: sum(r.get(k, 0) for r in rows) for k in ("input_tokens", "output_tokens", "ms")},
        }
    pairs = {}
    mixed = outcomes["mixed"]
    for arm in ARMS[1:]:
        other = outcomes[arm]
        matched = mixed.keys() & other.keys()
        pairs[arm] = {"mixed_only": sum(mixed[i] and not other[i] for i in matched),
                      "other_only": sum(other[i] and not mixed[i] for i in matched),
                      "both_correct": sum(mixed[i] and other[i] for i in matched),
                      "both_wrong": sum(not mixed[i] and not other[i] for i in matched),
                      "missing": count - len(matched)}
    return {"mode": protocol["mode"], "status": "incomplete" if failure else "complete", "error": failure,
            "audit": integrity, "arms": arms, "paired_D": pairs, "scores": scores,
            **{k: sum(a[k] for a in arms.values()) for k in ("model_calls", "unknown_usage", "errors",
               "missing_stages", "wrong_stages", "request_bytes", "input_tokens", "output_tokens", "ms")}}


def replay(folder: Path) -> dict:
    """Читаем только локальную копию БД. Никаких запросов модели, ключей или кода из архива."""
    raw_plan = (folder / "plan.json").read_bytes()
    saved = json.loads(raw_plan)
    protocol = plan(saved["mode"] == "live")
    # Версия ядра фиксируется для отчёта. Совместимость проверяем по реальным проекциям.
    protocol["core"] = saved["core"]
    check(canonical(saved) == canonical(protocol), "plan_mismatch")
    raw_trials = (folder / "trials.jsonl").read_bytes()
    trials = [json.loads(line) for line in raw_trials.splitlines()]
    with tempfile.TemporaryDirectory(prefix="relay-v2-") as scratch:
        db = Path(scratch) / "relay.sqlite3"
        shutil.copyfile(folder / db.name, db)
        wal = folder / (db.name + "-wal")
        if wal.exists():
            shutil.copyfile(wal, db.parent / wal.name)
        summary = grade(Store(db), protocol, trials)
    return {**summary, "core": saved["core"], "plan_sha256": sha256(raw_plan).hexdigest(),
            "trials_sha256": sha256(raw_trials).hexdigest()}


def audit(folder: Path) -> dict:
    result = replay(folder)
    check(canonical(result) == canonical(json.loads((folder / "summary.json").read_bytes())), "summary_mismatch")
    return result


def run(folder: Path, live: bool = False) -> dict:
    folder.mkdir(parents=True, exist_ok=False)
    protocol = plan(live)
    pilot.write_json(folder / "plan.json", protocol)
    collect(folder, protocol)
    summary = replay(folder)
    pilot.write_json(folder / "summary.json", summary)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Сравнить четыре ветви передачи исследований", allow_abbrev=False)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--output", type=Path, help="новый каталог опыта")
    target.add_argument("--audit", type=Path, help="пересчитать сохранённый опыт без API")
    parser.add_argument("--live", action="store_true", help="платно: до 128 независимых вызовов без повторов")
    args = parser.parse_args(argv)
    if args.audit and args.live:
        parser.error("--audit несовместим с --live")
    try:
        summary = audit(args.audit) if args.audit else run(args.output, args.live)
    except pilot.PilotError as error:
        print("Ошибка проверки:", error)
        return 1
    print(json.dumps({k: v for k, v in summary.items() if k != "scores"}, indent=2))
    return 0 if summary["status"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
