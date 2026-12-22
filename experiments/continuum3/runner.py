"""Явный запуск/продолжение. При неопределённом исходе расход не повторяется."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from continuum_next.ledger import canonical
from continuum_next.privacy import contains_secret
from . import worlds
from .protocol import INPUT, OUTPUT, SECONDS, digest, manifest, request
from .scores import summarize
from .trial import run_world

ROOT = Path(__file__).resolve().parents[2]


class Stop(RuntimeError):
    pass


def save(path, data):
    raw = (canonical(data)+"\n").encode()
    with path.open("xb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())


def load(path):
    return json.loads(path.read_bytes())


def describe(plan):
    return {k: v for k, v in plan.items() if k != "hashes"} | {"commitment": digest(plan)}


def prepare(folder, mode):
    plan = manifest(mode)
    folder.mkdir(parents=True, exist_ok=False)
    save(folder / "plan.json", plan)
    return describe(plan)


def _worker():
    # Только фиксированный Responses-транспорт из старого пилота, без сетевых повторов.
    from dotenv import dotenv_values
    from experiments.pilot import PilotError, ask

    key = dotenv_values(ROOT / ".env", encoding="utf-8-sig", interpolate=False).get("OPENAI_API_KEY")
    row = {}
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        row["error"] = "missing_key"
    else:
        try:
            row["answer"] = ask(json.load(sys.stdin), key, row)
        except PilotError as exc:
            row["error"] = str(exc)
    print(canonical(row))


def live(body):
    cmd = [sys.executable, "-X", "utf8", "-c", "from experiments.continuum3.runner import _worker; _worker()"]
    try:
        p = subprocess.run(cmd, input=canonical(body).encode(), cwd=ROOT, capture_output=True, timeout=SECONDS)
        if p.returncode:
            raise Stop("unknown_worker_outcome")
        return json.loads(p.stdout)
    except (subprocess.TimeoutExpired, ValueError, OSError):
        raise Stop("unknown_request_outcome") from None


def wrong(role, payload):
    answer = worlds.offline(role, payload)
    if role == "publish":
        if payload["prior"]:
            answer["version"] = "wrong"
        else:
            answer["forecast"] += 1
    elif role == "read":
        answer.update(action="INVALID", sources=["wrong"], basis=["missing"])
    return answer


def validate_answer(body, answer):
    props = body["text"]["format"]["schema"]["properties"]
    if not isinstance(answer, dict) or set(answer) != set(props):
        raise Stop("unexpected_answer_fields")
    for key, field in props.items():
        value = answer[key]
        kind = field["type"]
        if ((kind == "array" and (not isinstance(value, list) or not all(isinstance(s, str) for s in value)))
                or (kind == "integer" and type(value) is not int)
                or (kind == "string" and not isinstance(value, str))):
            raise Stop("malformed_answer")
    if contains_secret(canonical(answer)):
        raise Stop("sensitive_model_output")


class Tape:
    def __init__(self, path, plan, audit, stop_after):
        self.path, self.plan, self.audit, self.stop_after = path, plan, audit, stop_after
        self.mode = plan["mode"]
        self.chain = digest(plan)
        self.records = []
        self.model = None
        self.world = None
        self.replaying = True

    def ask(self, group):
        def execute(role, payload, skip=None):
            index = len(self.records)
            if index >= self.plan["slots"]:
                raise Stop("call_budget")
            name = self.path / f"step-{index:03}.json"
            body = request(role, payload) if not skip else {}
            size = len(canonical(body).encode())
            # Консервативная отсечка по байтам с запасом на обрамление. Не обрезаем ввод.
            if size > INPUT-2048 or contains_secret(canonical(body)):
                raise Stop("input_budget_or_sensitive_data")
            planned = dict(slot=index, world=self.world, group=group, role=role, skip=skip, request=body,
                           request_bytes=size, previous=self.chain)
            if name.exists():
                row = load(name)
                if (not self.replaying or not all(row.get(k) == v for k, v in planned.items())
                        or row.get("hash") != digest({k: v for k, v in row.items() if k != "hash"})):
                    raise Stop("request_or_chain_drift")
                if not skip and self.mode != "live":
                    expected = (wrong if self.mode == "wrong" else worlds.offline)(role, payload)
                    if expected != row.get("answer"):
                        raise Stop("offline_answer_mismatch")
            else:
                if self.audit:
                    raise Stop("incomplete_journal")
                if self.stop_after is not None and index >= self.stop_after:
                    raise Stop("intentional_pause")
                if name.with_suffix(".reserve").exists():
                    raise Stop("unknown_request_outcome")
                if self.replaying and any(int(p.stem.split("-")[1]) > index for p in self.path.glob("step-*.json")):
                    raise Stop("gap_in_journal")
                self.replaying = False
                marker = name.with_suffix(".reserve")
                if self.mode == "live" and not skip:
                    if time.time() + SECONDS > load(self.path / "started.json")["deadline"]:
                        raise Stop("wall_budget")
                    # Оставляем резервацию навсегда. Если ответа нет, никто не посылает вызов повторно.
                    save(marker, dict(request=digest(planned), input_tokens=INPUT, output_tokens=OUTPUT,
                                      seconds=SECONDS, started=time.time()))
                started = time.monotonic()
                if skip:
                    reply = {"answer": {}}
                elif self.mode == "live":
                    print(f"API {index+1}/{self.plan['slots']} world={self.world} {group}/{role}", flush=True)
                    reply = live(body)
                else:
                    reply = {"answer": (wrong if self.mode == "wrong" else worlds.offline)(role, payload)}
                if contains_secret(canonical(reply)):
                    raise Stop("sensitive_model_output")
                row = dict(**planned, **reply, ms=round(1000*(time.monotonic()-started), 3))
                row["hash"] = digest(row)
                save(name, row)
            if self.mode == "live" and not skip:
                if (not name.with_suffix(".reserve").is_file() or
                        load(name.with_suffix(".reserve"))["request"] != digest(planned)):
                    raise Stop("missing_reservation")
            self.records.append(row)
            self.chain = row["hash"]
            if "error" in row:
                raise Stop(row["error"])
            if skip:
                return {}
            if self.mode == "live":
                if self.model and row["model"] != self.model:
                    raise Stop("model_changed")
                self.model = row["model"]
                if not (0 <= row["input_tokens"] <= INPUT and 0 <= row["output_tokens"] <= OUTPUT):
                    raise Stop("usage_outside_reservation")
            validate_answer(body, row["answer"])
            return row["answer"]
        return execute


def verify_journal(evidence):
    # Идентификаторы и время меняются при повторном исполнении: проверяем сохранённые цепочки отдельно.
    def check(events, audit):
        heads, revisions = {}, {}
        for seq, row in enumerate(events, 1):
            key = row["task_id"]
            if (row["seq"] != seq or row["revision"] != revisions.get(key, 0)+1
                    or row["previous"] != heads.get(key, "0"*64)
                    or row["digest"] != digest({k: v for k, v in row.items() if k != "digest"})):
                raise Stop("invalid_evidence_event")
            revisions[key] = row["revision"]
            heads[key] = row["digest"]
        if len(events) != audit["events"] or digest(dict(workspace=audit["workspace"], heads=heads)) != audit["anchor"]:
            raise Stop("invalid_evidence_anchor")
    for org in ("solo", "handoff"):
        check(evidence[org]["events"], evidence[org]["audit"])
    base = evidence["handoff"]["events"]
    forks = evidence["forks"]
    for k in ("changed", "neighbor"):
        check(base+forks[k+"_events"], forks[k+"_audit"])
    recovery = evidence["recovery"]
    check(base+forks["changed_events"]+recovery["events"], recovery["audit"])


def execute(folder: Path, command: str, *, approval=None, stop_after=None):
    plan = load(folder / "plan.json")
    mode = plan["mode"]
    if plan != manifest(mode):
        raise Stop("plan_or_code_drift")
    audit = command == "audit"
    paid = mode == "live"
    if not audit and paid and approval != digest(plan):
        raise Stop("supply the reviewed plan commitment using --approve")
    if not audit and (folder / "summary.json").exists():
        raise Stop("already_complete_use_audit")
    if command == "resume" and any(
            load(p)["reason"] != "intentional_pause" for p in folder.glob("stop-*.json")):
        raise Stop("terminal_stop_review_before_new_series")
    if command == "run":
        if set(p.name for p in folder.iterdir()) != {"plan.json"}:
            raise Stop("not_a_new_run")
        save(folder/"started.json", dict(start=time.time(), deadline=time.time()+plan["wall_seconds"]))
    if not (folder/"started.json").is_file():
        raise Stop("not_started")
    tape = Tape(folder, plan, audit, stop_after)
    trials = []
    proof = []
    try:
        for index, specification in enumerate(plan["worlds"]):
            tape.world = index
            world = worlds.generate(plan["split"], index)
            if digest(world) != specification["commitment"]:
                raise Stop("world_drift")
            started = time.monotonic()
            with tempfile.TemporaryDirectory() as work:
                row, evidence = run_world(Path(work), world, index, mode, tape.ask)
            path = folder / f"world-{index}.json"
            if path.exists():
                saved = load(path)
                row["memo_ns"] = saved["trial"]["memo_ns"]
                if (row != saved["trial"] or saved["chain"] != tape.chain
                        or saved["evidence_digest"] != digest(saved["evidence"])):
                    raise Stop("score_or_snapshot_drift")
                verify_journal(saved["evidence"])
            elif audit:
                raise Stop("missing_world_evidence")
            else:
                verify_journal(evidence)
                saved = dict(trial=row, chain=tape.chain, evidence=evidence, evidence_digest=digest(evidence),
                             wall_ms=round((time.monotonic()-started)*1000, 3))
                save(path, saved)
            trials.append(row)
            proof.append(digest(saved))
        if (len(tape.records) != plan["slots"] or len(list(folder.glob("step-*.json"))) != plan["slots"]):
            raise Stop("incomplete_or_extra_slots")
        summary = summarize(trials, tape.records, plan["slots"])
        summary.update(mode=mode, model=tape.model, final=tape.chain, proof=proof, plan=digest(plan),
                       world_ms=[load(folder/f"world-{i}.json")["wall_ms"] for i in range(len(trials))],
                       actual_calls=sum(not r["skip"] for r in tape.records))
        if audit:
            if not (folder/"summary.json").exists() or summary != load(folder/"summary.json"):
                raise Stop("summary_drift")
        else:
            save(folder/"summary.json", summary)
        return summary
    except (Stop, ValueError, RuntimeError, OSError, KeyError) as exc:
        if not audit:
            reason = str(exc) if isinstance(exc, Stop) else type(exc).__name__
            save(folder / f"stop-{time.time_ns()}.json",
                 dict(reason=reason, records=len(tape.records), worlds=len(trials), planned=plan["slots"],
                      remaining=plan["slots"]-len(tape.records), chain=tape.chain))
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("estimate", "prepare", "run", "resume", "audit"))
    parser.add_argument("folder", type=Path, nargs="?")
    parser.add_argument("--mode", choices=("offline", "wrong", "live"), default="offline")
    parser.add_argument("--approve")
    parser.add_argument("--stop-after", type=int)
    args = parser.parse_args()
    if args.command != "estimate" and args.folder is None:
        parser.error("specify a run directory")
    try:
        if args.command == "estimate":
            result = describe(manifest(args.mode))
        elif args.command == "prepare":
            result = prepare(args.folder, args.mode)
        else:
            result = execute(args.folder, args.command, approval=args.approve, stop_after=args.stop_after)
        print(json.dumps(result, indent=2))
    except (Stop, OSError, ValueError, KeyError) as exc:
        parser.exit(2, f"STOP: {exc if isinstance(exc, Stop) else type(exc).__name__}\n")


if __name__ == "__main__":
    main()
