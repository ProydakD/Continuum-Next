"""Ограниченный эксперимент. Ни CLI, ни MCP не вызывают этот модуль."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import time

from continuum_next import Store
from continuum_next.ledger import canonical
from continuum_next.selection import select_claims
from examples.dispatch_rule import allocate
from .dispatch import ARMS, LINES, READER, WRITER, presentations, score, worlds

MODEL = "gpt-6-luna"
SECOND_READER = "gpt-6.2-sol"
LIMIT = 1000
OUT = {"feasible": {"type": "array", "items": {"type": "string", "enum": list(LINES)}},
       "selected": {"type": "string", "enum": [*LINES, "NONE"]}, "total": {"type": "integer"}}


class PilotError(Exception):
    """Только фиксированный диагностический код, не содержимое HTTP."""


def request_body(payload: dict, writer: bool, model: str = MODEL) -> dict:
    fields = {"memo": {"type": "string"}} if writer else OUT
    return {"model": model, "store": False, "reasoning": {"effort": "low" if model == SECOND_READER else "none"},
            "max_output_tokens": LIMIT, "instructions": WRITER if writer else READER,
            "input": canonical(payload), "text": {"format": {
                "type": "json_schema", "name": "dispatch", "strict": True,
                "schema": {"type": "object", "properties": fields, "required": list(fields),
                           "additionalProperties": False}}}}


def ask(body: dict, key: str, record: dict) -> dict:
    import httpx

    try:
        # Каждый запрос независим. Без инструментов, прошлой беседы, редиректов и повторов.
        response = httpx.post("https://api.openai.com/v1/responses", json=body,
                              headers={"Authorization": f"Bearer {key}"},
                              trust_env=False, timeout=60, follow_redirects=False)
        if response.status_code != 200:
            raise PilotError(f"http_{response.status_code}")
        result = response.json()
        actual = result["model"]
        if not re.fullmatch(re.escape(body["model"]) + r"(-\d{4}-\d{2}-\d{2})?", actual):
            raise PilotError("unexpected_model")
        record.update(model=actual, input_tokens=int(result["usage"]["input_tokens"]),
                      output_tokens=int(result["usage"]["output_tokens"]))
        if result.get("status") != "completed":
            raise PilotError("incomplete")
        parts = [p for item in result["output"] if item.get("type") == "message" for p in item["content"]]
        if len(parts) != 1 or parts[0]["type"] != "output_text":
            raise PilotError("no_structured_output")
        answer = json.loads(parts[0]["text"])
        if not isinstance(answer, dict) or key in canonical(answer):
            raise PilotError("unexpected_output")
        return answer
    except httpx.HTTPError as error:
        raise PilotError(type(error).__name__) from None
    except (KeyError, ValueError, TypeError) as error:
        raise PilotError("invalid_response_" + type(error).__name__) from None


def write_json(path: Path, obj: dict) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as output:
        json.dump(obj, output, ensure_ascii=False, indent=2)
        output.write("\n")


def preflight(store: Store, case: dict, memo: str) -> dict:
    task = store.create_task("Dispatch", "Plan an order", "Collect evidence")
    task_id = task["id"]
    store.claim_task(task_id, expected_revision=1)
    store.checkpoint_task(task_id, "New observations", memo, expected_revision=2, entries=case["early"])
    other = Store(store.path, actor="B")
    other.claim_task(task_id, expected_revision=3)
    other.checkpoint_task(task_id, "Allocate capacity", "Update filed", expected_revision=4,
                          entries=case["delta"])
    reader = Store(store.path, actor="C")
    views = presentations(reader, task_id)
    if views["journal"] != {"initial": case["early"], "changes": case["delta"]}:
        raise PilotError("history_mismatch")
    if views["memo"]["memo"] != memo.strip():
        raise PilotError("memo_mismatch")
    rates = {obs["claim"]: int(obs["text"].split(";")[0].split("=")[1])
             for obs in views["next"]["evidence"] if obs["claim"] in LINES}
    active = [c["id"] for c in views["next"]["claims"] if c["id"] in LINES and c["state"] == "supported"]
    if sum(rates[i] for i in active) * case["query"]["hours"] != case["oracle"]["total"]:
        raise PilotError("projection_mismatch")
    selection = select_claims(reader.handoff(task_id), list(LINES))
    if allocate(selection, **case["query"]) != case["oracle"]:
        raise PilotError("rule_mismatch")
    views["shortlist"] = {k: selection[k] for k in ("included", "excluded")}
    views["basis"] = {**views["shortlist"], "basis": selection["basis"]}
    return views


def run(folder: Path, live: bool, focused: bool = False, model: str = MODEL, basis_only: bool = False) -> int:
    if basis_only and (not focused or model != SECOND_READER):
        raise ValueError("the basis diagnostic requires the focused Sol panel")
    if model not in (MODEL, SECOND_READER) or (model == SECOND_READER and not focused):
        raise ValueError("the second reader requires --focused")
    seed = 90453 if focused else 38601
    arms = ("shortlist", "journal", "next") if focused else ARMS
    if basis_only:
        arms = ("basis",)
    cases = worlds(seed)
    if focused:
        for case in cases:
            case["order"] = ["basis"] if basis_only else ["shortlist" if a == "memo" else a for a in case["order"]]
    folder.mkdir(parents=True, exist_ok=False)
    files = sorted(p for directory in ("experiments", "continuum_next", "examples")
                   for p in Path(directory).glob("*.py"))
    name = "dispatch-focus-v1" if focused else "dispatch-v1"
    plan = {"name": "dispatch-basis-diagnostic" if basis_only else name, "seed": seed,
            "live": live, "model": model, "output_limit": LIMIT, "no_retries": True,
            "reasoning": "low" if model == SECOND_READER else "none",
            "python": sys.version.split()[0], "max_calls": len(cases) * (len(arms) + int(not focused)) if live else 0,
            "metric": "all three fields correct per world; missing answers count as not correct",
            "secondary": ["selected", "total", "feasible", "observed input+output tokens"],
            "stop": "stop on first technical failure; no replacement", "writer": WRITER, "reader": READER,
            "hashes": {p.as_posix(): sha256(p.read_bytes()).hexdigest() for p in files}, "cases": cases}
    write_json(folder / "plan.json", plan)
    summary = {"mode": "live" if live else "offline_transport", "planned_worlds": len(cases),
               "model_calls": 0, "transport_cases": 0, "status": "incomplete", "unknown_usage": 0}
    totals = {arm: {"input_tokens": 0, "output_tokens": 0, "completed": 0}
              for arm in (arms if focused else ("writer", *arms))}
    if live:
        summary["arms"] = totals
        for arm in arms:
            totals[arm].update(exact=0, selected=0, feasible=0, total=0)

    def evaluate(case: dict, arm: str, payload: dict) -> dict:
        record = {"world": case["id"], "arm": arm, "request": request_body(payload, arm == "writer", model)}
        before = time.monotonic()
        summary["model_calls"] += 1
        try:
            answer = ask(record["request"], key, record)
            if arm == "writer":
                if set(answer) != {"memo"} or not isinstance(answer["memo"], str) or not 1 <= len(answer["memo"].strip()) <= 4000:
                    raise PilotError("bad_memo")
            else:
                try:
                    record["correct"] = score(answer, case["oracle"])
                except ValueError:
                    raise PilotError("invalid_answer") from None
                for field, yes in record["correct"].items():
                    totals[arm][field] += yes
            totals[arm]["completed"] += 1
            record["answer"] = answer
            return answer
        except PilotError as error:
            record["error"] = str(error)
            raise
        finally:
            record["ms"] = round((time.monotonic() - before) * 1000)
            if "output_tokens" not in record:
                summary["unknown_usage"] += 1
            else:
                for k in ("input_tokens", "output_tokens"):
                    totals[arm][k] += record[k]
            with (folder / "trials.jsonl").open("a", encoding="utf-8", newline="\n") as log:
                log.write(canonical(record) + "\n")
            print("world", case["id"], arm, record.get("error", record.get("correct", "memo")), flush=True)

    try:
        key = ""
        if live:
            from dotenv import dotenv_values
            key = dotenv_values(Path(".env"), encoding="utf-8-sig", interpolate=False).get("OPENAI_API_KEY")
            if not key or not key.isascii() or not key.isprintable() or " " in key:
                raise PilotError("invalid_or_missing_key")
        store = Store(folder / "trial.sqlite3", actor="A")
        for case in cases:
            memo = "initial observations"
            if live and not focused:
                memo = evaluate(case, "writer", {"initial": case["early"]})["memo"]
            views = preflight(store, case, memo)
            summary["transport_cases"] += 1
            if live:
                for arm in case["order"]:
                    evaluate(case, arm, {"record": views[arm], "query": case["query"]})
        summary["audit"] = store.audit()
        summary["status"] = "complete"
    except PilotError as error:
        summary["error"] = str(error)
    finally:
        write_json(folder / "summary.json", summary)
        print(json.dumps(summary, indent=2))
    return 0 if summary["status"] == "complete" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Сравнить три представления на синтетических заказах")
    parser.add_argument("--live", action="store_true", help="платно: до 48 запросов к OpenAI без повторов")
    parser.add_argument("--focused", action="store_true", help="новая панель с выборкой, до 36 запросов с --live")
    parser.add_argument("--sol", action="store_true", help="повтор панели --focused с Sol/low вместо Luna/none")
    parser.add_argument("--basis-only", action="store_true", help="только диагностика оснований: Sol, до 12 запросов")
    parser.add_argument("--output", type=Path, required=True, help="новый каталог")
    args = parser.parse_args()
    if args.basis_only:
        args.focused = args.sol = True
    if args.sol and not args.focused:
        parser.error("--sol requires --focused")
    raise SystemExit(run(args.output, args.live, args.focused, SECOND_READER if args.sol else MODEL, args.basis_only))
