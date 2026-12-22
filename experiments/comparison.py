"""Три способа передачи. Ключ читает только явный --live, после заморозки синтетической панели."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time
from hashlib import sha256
from pathlib import Path

from continuum_next import Store, __version__
from continuum_next.ledger import canonical

from . import pilot
from .comparison_cases import ARMS, FIELDS, PROMPT, corpus, document
from .relay_v2 import live_key

LIMIT = 5
INPUT_BYTES = 4096
MAX_INPUT_TOKENS = 1800
OUTPUT_TOKENS = 384
ARCHIVED_CORE = "2.0.0"
ARCHIVED_PLANS = {
    "b08e8c55802da6c3a4b89a17a7b6cdd7a5db750454aee91516135206435f1241",
    "b39521cbdc4a07afe1842cf509782d8ce3e82464e244ec9ba65efc55fe03ea2a",
}


def fingerprint(data) -> str:
    return sha256(canonical(data).encode()).hexdigest()


def protocol(live: bool, panel: str = "first", *, core: str = ARCHIVED_CORE) -> dict:
    """По умолчанию воспроизводим две замороженные панели; новый запуск указывает своё ядро."""
    if panel == "first":
        notes, cases = corpus()
    elif panel == "natural":
        from .comparison_transfer import corpus as transfer

        notes, cases = transfer()
    else:
        raise ValueError("unknown evaluation panel")
    return {**({"panel": panel} if panel != "first" else {}),
            "schema": "continuum.comparison/1", "mode": "live" if live else "retrieval",
            "model": pilot.MODEL if live else None, "reasoning": "none", "limit": LIMIT,
            "max_input_bytes": INPUT_BYTES, "max_input_tokens": MAX_INPUT_TOKENS, "max_output_tokens": OUTPUT_TOKENS,
            "max_calls": len(cases) * len(ARMS) if live else 0, "core": core,
            "instructions": PROMPT, "fields": FIELDS, "notes": notes, "cases": cases,
            "retrievers": {"palace": "Chroma MiniLM + union", "continuum": "index + local concepts",
                           "both": "round robin from equal single-arm lists, deduplicate on note id"},
            "stop": "First technical error or budget overflow, no retries. Missing answers fail the trial.",
            "switch": "Holdout: no loss in decision exacts or source hits, strictly fewer stale accepts, "
                      "no increase in missing sources or unnecessary repeats; complete within budget. "
                      "A real migration still requires a separate project transfer check."}


def _milliseconds(start: int) -> float:
    return round((time.perf_counter_ns() - start) / 1e6, 3)


def _palace(plan: dict, interpreter: Path, cache: Path) -> dict:
    """Ни конфигурацию, ни БД пользователя не передаём. Временный профиль удаляется после выхода процесса."""
    payload = {"limit": LIMIT, "notes": [{"id": n["id"], "room": n["group"], "text": document(n)}
                                        for n in plan["notes"]],
               "queries": {case["id"]: case["query"] for case in plan["cases"]}}
    with tempfile.TemporaryDirectory() as work:
        root = Path(work).resolve()
        target = root / ".cache/chroma/onnx_models/all-MiniLM-L6-v2/onnx"
        target.mkdir(parents=True)
        for file in ("model.onnx", "tokenizer.json", "special_tokens_map.json", "tokenizer_config.json",
                     "config.json", "vocab.txt"):
            shutil.copyfile(cache / file, target / file)
        env = {k: v for k, v in os.environ.items()
               if k.upper() in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "LANG")}
        env.update(HOME=str(root), USERPROFILE=str(root), MEMPALACE_PALACE_PATH=str(root / "palace"),
                   MEMPALACE_BACKEND="chroma", ANONYMIZED_TELEMETRY="False", HF_HUB_OFFLINE="1")
        script = Path(__file__).with_name("palace_reader.py").resolve()
        child = subprocess.run([str(interpreter.resolve()), "-I", "-B", str(script)], input=json.dumps(payload),
                               text=True, capture_output=True, cwd=root, env=env, timeout=300, check=False)
        if child.returncode:
            # В дочерний процесс попадают только синтетические записи и системные пути, ключ недоступен.
            raise RuntimeError(f"isolated MemPalace failed ({child.returncode}): {child.stderr[-900:]}")
        result = json.loads((root / "results.json").read_bytes())
        result["encoder_sha256"] = sha256((cache / "model.onnx").read_bytes()).hexdigest()
        return result


def _publish(store: Store, note: dict) -> str:
    if note["group"] == "decision":
        task = store.publish_rule(note["case"], note["text"], "demo", kind="business", scope=note["title"],
                                  reason=note["text"], source=note["source"], version=note["version"],
                                  conditions="demo", expected_revision=int(note["version"]) - 1)
        return task["id"]
    task = store.create_task(note["title"], note["title"], "Сверить", "demo")["id"]
    store.claim_task(task, "demo", expected_revision=1)
    entries = [dict(kind="claim", id="decision", text=note["text"]),
               dict(kind="evidence", id="basis", source=note["source"], claim="decision",
                    version=note["version"], conditions="demo", text=note["text"], stance="supports")]
    if note["group"] == "handoff":
        store.checkpoint_task(task, note["step"], note["text"], "demo", expected_revision=2, entries=entries)
    else:
        store.finish_task(task, note["text"], "demo", expected_revision=2, entries=entries, conclusions=["decision"])
    if note["group"] == "update":
        args = dict(source=note["source"], workspace="demo", conditions="demo", reason=note["text"],
                    version=note["version"])
        preview = store.impact(**args)
        if preview["tasks"]:
            store.impact(**args, confirm=preview["digest"])
    return task


def _continuum(plan: dict) -> dict:
    with tempfile.TemporaryDirectory() as work:
        db = Path(work) / "comparison.sqlite3"
        started = time.perf_counter_ns()
        store = Store(db, actor="pilot")
        by_id = {}
        for note in plan["notes"]:
            by_id[_publish(store, note)] = note
        result = {"write_ms": _milliseconds(started), "rows": {}}
        reader = Store(db, actor="reader", scope="demo")
        for case in plan["cases"]:
            query = case["query"]
            started = time.perf_counter_ns()
            response = reader.context(query, "demo", semantic=True, limit=LIMIT)
            elapsed = _milliseconds(started)
            if response != reader.context(query, "demo", semantic=True, limit=LIMIT, full_scan=True):
                raise ValueError("search index and event journal diverged")
            states = {}
            for card in response["matches"]:
                row = by_id[card["task_id"]]
                claim, = card["claims"]
                obs, = claim["evidence"]
                if (claim["text"], obs["source"], obs["version"], card.get("next_step", "")) != (
                        row["text"], row["source"], row["version"], row["step"]):
                    raise ValueError("the retrieval did not return the full note")
                states[row["id"]] = claim["state"]
            result["rows"][case["id"]] = dict(ids=list(states), states=states, read_ms=elapsed)
        return result


def combine(palace: list, continuum: list) -> list:
    ordered = []
    for i in range(max(len(palace), len(continuum))):
        for items in (palace, continuum):
            if i < len(items) and items[i] not in ordered:
                ordered.append(items[i])
    return ordered[:LIMIT]


def schedule(plan: dict, retrieval: dict):
    """Тело запроса восстанавливаем из закрытого списка синтетических текстов, а не произвольных файлов."""
    notes = {note["id"]: note for note in plan["notes"]}
    for case in plan["cases"]:
        key = case["id"]
        palace = retrieval["palace"]["rows"][key]
        continuum = retrieval["continuum"]["rows"][key]
        for arm in case["order"]:
            ids = combine(palace["ids"], continuum["ids"]) if arm == "both" else retrieval[arm]["rows"][key]["ids"]
            if len(ids) != len(set(ids)) or len(ids) > LIMIT:
                raise ValueError("bad retrieval size or duplicate id")
            records = []
            for uid in ids:
                record = {"note": document(notes[uid])}
                if arm != "palace" and uid in continuum["states"]:
                    state = continuum["states"][uid]
                    if state not in ("supported", "stale"):
                        raise ValueError("unexpected projection")
                    record["state"] = state
                records.append(record)
            content = canonical({"question": case["question"], "records": records})
            if len(content.encode()) > INPUT_BYTES:
                raise ValueError("input byte budget exceeded")
            body = {"model": plan["model"], "store": False, "reasoning": {"effort": plan["reasoning"]},
                    "max_output_tokens": OUTPUT_TOKENS, "instructions": PROMPT, "input": content,
                    "text": {"format": {"type": "json_schema", "name": "project_memory", "strict": True,
                                        "schema": {"type": "object", "properties": FIELDS,
                                                   "required": list(FIELDS), "additionalProperties": False}}}}
            yield case, arm, ids, body


def _valid(answer) -> bool:
    return (isinstance(answer, dict) and set(answer) == set(FIELDS) and isinstance(answer["answer"], str)
            and isinstance(answer["source"], str) and type(answer["repeat"]) is bool)


def _totals(plan, retrieval, schedule_rows, answers, group):
    rows = {}
    live = plan["mode"] == "live"
    for arm in ARMS:
        members = ("palace", "continuum") if arm == "both" else (arm,)
        total = {"cases": 0, "target_hit": 0, "decision_hits": 0, "read_ms": 0,
                 "payload_bytes": 0, "write_ms": round(sum(retrieval[m]["write_ms"] for m in members), 3)}
        if live:
            total.update(exact=0, decision_exact=0, handoff_exact=0, impact_exact=0,
                         missing_sources=0, stale_accepts=0, extra_rechecks=0, wrong_fields=0,
                         input_tokens=0, output_tokens=0, reader_ms=0, missing=0, manual_edits=0)
        for case, method, ids, body in schedule_rows:
            if method != arm or case["split"] != group:
                continue
            total["cases"] += 1
            total["read_ms"] += sum(retrieval[m]["rows"][case["id"]]["read_ms"] for m in members)
            total["payload_bytes"] += len(body["input"].encode())
            total["target_hit"] += case["target"] in ids
            total["decision_hits"] += case["target"] in ids and case["scenario"] == "decision"
            if not live:
                continue
            trial = answers.get((case["id"], arm), {})
            for field in ("input_tokens", "output_tokens", "reader_ms"):
                total[field] += trial.get(field, 0)
            if "answer" not in trial:
                total["missing"] += 1
                continue
            response = trial["answer"]
            expected = case["expected"]
            total["exact"] += response == expected
            total[case["scenario"] + "_exact"] += response == expected
            total["wrong_fields"] += sum(response[k] != expected[k] for k in FIELDS)
            total["missing_sources"] += response["source"] != expected["source"]
            total["stale_accepts"] += expected["repeat"] and response["answer"] not in ("RECHECK", "UNKNOWN")
            total["extra_rechecks"] += not expected["repeat"] and response["repeat"]
        total["read_ms"] = round(total["read_ms"], 3)
        rows[arm] = total
    return rows


def _read_plan(folder: Path) -> dict:
    plan = json.loads((folder / "plan.json").read_bytes())
    core = ARCHIVED_CORE if fingerprint(plan) in ARCHIVED_PLANS else __version__
    if plan != protocol(plan["mode"] == "live", plan.get("panel", "first"), core=core):
        raise ValueError("protocol changed since preregistration")
    return plan


def evaluate(folder: Path) -> dict:
    plan = _read_plan(folder)
    live = plan["mode"] == "live"
    retrieval = json.loads((folder / "retrieval.json").read_bytes())
    if retrieval["plan"] != fingerprint(plan):
        raise ValueError("retrieval does not match the panel")
    requests = list(schedule(plan, retrieval))
    trials = [json.loads(row) for row in (folder / "trials.jsonl").read_bytes().splitlines()]
    answers = {}
    failed = False
    actual_models = set()
    if len(trials) > plan["max_calls"]:
        raise ValueError("unexpected calls")
    for trial, (case, arm, ids, body) in zip(trials, requests, strict=False):
        if (failed or trial["request"] != fingerprint(body) or trial["ids"] != ids
                or (trial["case"], trial["arm"]) != (case["id"], arm)):
            raise ValueError("unexpected reader trial or retry")
        failed = "error" in trial
        if not failed:
            if not _valid(trial["answer"]) or not 0 < trial["input_tokens"] <= MAX_INPUT_TOKENS or not (
                    0 < trial["output_tokens"] <= OUTPUT_TOKENS):
                raise ValueError("invalid answer or budget")
            actual_models.add(trial["model"])
        answers[case["id"], arm] = trial
    complete = not failed and len(trials) == plan["max_calls"] and (not live or len(actual_models) == 1)
    panels = {group: _totals(plan, retrieval, requests, answers, group) for group in ("development", "holdout")}
    a, b = panels["holdout"]["palace"], panels["holdout"]["continuum"]
    gate = bool(live and complete and b["decision_exact"] >= a["decision_exact"]
                and b["decision_hits"] >= a["decision_hits"] and b["stale_accepts"] < a["stale_accepts"]
                and b["missing_sources"] <= a["missing_sources"] and b["extra_rechecks"] <= a["extra_rechecks"])
    return {"mode": plan["mode"], "status": "complete" if complete else "incomplete", "model_calls": len(trials),
            "models": sorted(actual_models), "switch_gate_passed": gate, "plan_sha256": fingerprint(plan),
            "retrieval_sha256": fingerprint(retrieval), "trials_sha256": fingerprint(trials), **panels}


def check_use(folder: Path) -> dict:
    """Повторить только выбор и фильтрацию после опыта. Это не новые ответы модели."""
    plan = _read_plan(folder)
    cases = [c for c in plan["cases"] if c["scenario"] == "impact" and c["split"] == "holdout"]
    notes = {note["id"]: note for note in plan["notes"]}
    results = []
    with tempfile.TemporaryDirectory() as work:
        store = Store(Path(work) / "decisions.db", actor="pilot")
        tasks = {n["id"]: _publish(store, n) for n in plan["notes"]}
        reader = Store(store.path, scope="demo")
        for case in cases:
            target = case["target"]
            query = case["query"]
            requested = dict(workspace="demo", semantic=True, limit=LIMIT, for_use=True)
            response = reader.context(query, **requested)
            if response != reader.context(query, full_scan=True, **requested):
                raise ValueError("guarded context differs from replay")
            hit = next((r for r in response["matches"] if r["task_id"] == tasks[target]), None)
            claim = hit["claims"][0] if hit and hit["claims"] else {}
            source = case["expected"]["source"]
            repeat = case["expected"]["repeat"]
            expected = "recheck" if repeat else "use"
            original = notes[target]["text"]
            if repeat:
                body_ok = ("text" not in claim and not any("text" in e for e in claim.get("evidence", []))
                           and original not in canonical(response))
            else:
                body_ok = claim.get("text") == original
            valid = (claim.get("action") == expected and body_ok and claim.get("accepted_at_close") is True
                     and any(e["source"] == source for e in claim["evidence"]))
            results.append(dict(case=case["id"], target=target, source=source, expected=expected,
                                action=claim.get("action"), correct=valid))
    return {"schema": "continuum.reuse-check/1", "model_calls": 0, "plan_sha256": fingerprint(plan),
            "cases": len(cases), "correct": sum(r["correct"] for r in results),
            "status": "complete" if cases and all(r["correct"] for r in results) else "failed",
            "results": results}


def run(folder: Path, interpreter: Path, cache: Path, live: bool = False, *, panel: str = "first") -> dict:
    plan = protocol(live, panel, core=__version__)
    folder.mkdir(exist_ok=False, parents=True)
    pilot.write_json(folder / "plan.json", plan)
    retrieval = {"plan": fingerprint(plan), "palace": _palace(plan, interpreter, cache), "continuum": _continuum(plan)}
    pilot.write_json(folder / "retrieval.json", retrieval)
    requests = list(schedule(plan, retrieval))
    with (folder / "trials.jsonl").open("x", encoding="utf-8", newline="\n") as log:
        if live:
            key = live_key()
            actual = None
            for case, arm, ids, body in requests:
                started = time.perf_counter_ns()
                trial = {"case": case["id"], "arm": arm, "ids": ids, "request": fingerprint(body)}
                try:
                    answer = pilot.ask(body, key, trial)
                    if actual and actual != trial["model"]:
                        raise pilot.PilotError("model_changed")
                    actual = trial["model"]
                    if not _valid(answer):
                        raise pilot.PilotError("invalid_response")
                    if trial["input_tokens"] > MAX_INPUT_TOKENS or trial["output_tokens"] > OUTPUT_TOKENS:
                        raise pilot.PilotError("token_budget")
                    trial["answer"] = answer
                except pilot.PilotError as error:
                    trial["error"] = str(error)
                trial["reader_ms"] = _milliseconds(started)
                log.write(canonical(trial) + "\n")
                log.flush()
                if "error" in trial:
                    break
    result = evaluate(folder)
    pilot.write_json(folder / "summary.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description="MemPalace / Continuum / оба: только синтетические материалы")
    parser.add_argument("folder", type=Path, help="новый каталог результатов или архив для --audit")
    parser.add_argument("--palace-python", type=Path, help="Python в окружении MemPalace с Chroma")
    parser.add_argument("--panel", choices=("first", "natural"), default="first",
                        help="основное сравнение или перенос на 18 новых вопросов без названий задач")
    parser.add_argument("--model-cache", type=Path,
                        default=Path.home() / ".cache/chroma/onnx_models/all-MiniLM-L6-v2/onnx")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true", help="платно: 54 независимых вызова OpenAI, без повторов")
    mode.add_argument("--audit", action="store_true", help="пересчитать сохранённые результаты без сети и модели")
    mode.add_argument("--check-use", action="store_true",
                      help="проверить context --for-use на отложенных изменениях API без модели")
    args = parser.parse_args()
    if args.check_use:
        result = check_use(args.folder)
    elif args.audit:
        result = evaluate(args.folder)
        if result != json.loads((args.folder / "summary.json").read_bytes()):
            raise ValueError("summary mismatch")
    else:
        if not args.palace_python:
            parser.error("please specify --palace-python")
        result = run(args.folder, args.palace_python, args.model_cache, args.live, panel=args.panel)
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
