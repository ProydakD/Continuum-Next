"""R2: smoke, предел, локальный запуск или возобновление синтетической серии."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import cases
from .protocol import SECONDS, manifest
from .sandbox import NEXT, REPO, digest, invoke, ms, packed, prepare, size, snapshot, storage


def save(path, value):
    with path.open("xb") as file:
        file.write(packed(value) + b"\n")


def freeze(cfg, plan, target):
    """Фиксировать исходники один раз, даже если соседний процесс меняет рабочее дерево."""
    for package in ("continuum_next", "experiments/cn_experience"):
        for path in (REPO / package).rglob("*.py"):
            if package.startswith("experiments") and path.name not in ("strategy.py", "__init__.py"):
                continue
            dst = target / path.relative_to(REPO)
            dst.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(path, dst)
            if package.startswith("experiments"):
                if digest(dst.read_bytes()) != plan["sources"]["cn_experience/" + path.name]:
                    raise ValueError("strategy changed")
    if snapshot(target) != plan["arms"]["B7"]:
        raise ValueError("candidate changed while freezing")
    cfg.candidate = target


def smoke(cfg, plan):
    case = list(cases.projects())[1]
    result = {}
    for arm in plan["arms"]:
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            prepare(root, arm, cfg)
            options = {}
            if arm != "B0":
                cases.install(root, case, "old")
                options = cases.historical_input(root, case, cfg.mode)
            saved = invoke(root, cfg, arm, "write", case["module"], **options)
            before = invoke(root, cfg, arm, "read", case["module"])
            cases.install(root, case, "current")
            after = invoke(root, cfg, arm, "read", case["module"])
            row = dict(saved=saved, before=cases.visible(case, before)["history"],
                       after=cases.visible(case, after)["history"], storage_bytes=storage(root))
            if arm in NEXT:
                row["close"] = invoke(root, cfg, arm, "finish", case["module"], task_id=after["task_id"])
            if arm in {"B3", "B5"} and not before["results"]:
                raise RuntimeError(f"{arm} did not return the initial record")
            if arm == "B3":
                row["encoder_tokens"] = sum(x["encoder_tokens"] for x in (saved, before, after))
            result[arm] = row
    return dict(smoke=result, unavailable=plan["unavailable"], plan=plan)


def decide(cfg, row, view, assignment, proof):
    prompt = cases.QUESTION + "\n" + packed(view).decode()
    if len(prompt.encode()) > 6656:
        raise ValueError("prompt exceeds common bound")
    row["prompt_sha256"] = digest(prompt.encode())
    row["prompt_bytes"] = len(prompt.encode())
    if not cfg.reader:
        choice = cases.choose(view)
    else:
        from experiments import cn_reader
        if time.perf_counter() + 91 >= cfg.deadline:
            raise TimeoutError("no time for model")
        row.update(usd=None, tokens_in=None, tokens_out=None, wait_ms=None, model_called=True)
        reply = cn_reader.read(prompt, assignment)
        row.update({name: reply.get(name) for name in
                    ("reported_model", "reported_effort", "response_sha256", "cached", "cache_write")})
        row.update({name: reply[name] for name in ("usd", "tokens_in", "tokens_out", "wait_ms")})
        if row["tokens_in"] is not None:
            row["tokens_in"] += row["encoder_tokens"]
        if reply["status"] != "ok":
            row.update(status=reply["status"], reason=reply["reason"])
            return None
        choice = cases.parse(reply["text"])
    row["first"] = cases.code(choice)
    # Отдельная запись до вмешательства фильтра; только синтетические данные.
    save(proof, dict(assignment=assignment, question=cases.QUESTION, view=view, choice=choice,
                     manifest_sha256=row["manifest_sha256"], prompt_sha256=row["prompt_sha256"]))
    return choice


def trial(cfg, root, case, arm, assignment, row, proof):
    begin = time.perf_counter()
    cfg.deadline = begin + SECONDS
    try:
        prepare(root, arm, cfg)
        module = case["module"]
        if arm != "B0":
            cases.install(root, case, "old")
            previous = cases.historical_input(root, case, cfg.mode)
            row["preparation"] = invoke(root, cfg, arm, "write", module,
                                        **({} if arm == "B7" else previous))
            row["preparation_ms"] = ms(begin)
            if not row["preparation"]["stored"]:
                raise ValueError("missing stored record")
        update = time.perf_counter()
        cases.install(root, case, "current")
        memory = invoke(root, cfg, arm, "read", module) if arm != "B0" else {}
        row["update_ms"] = ms(update)
        if arm == "B3":
            for key in ("encoder_calls", "encoder_tokens"):
                row[key] = row["preparation"][key] + memory[key]
            if row["encoder_calls"] != 2 or not 0 < row["encoder_tokens"] <= 512:
                raise ValueError("encoder accounting mismatch")
            row["tokens_in"] = row["encoder_tokens"]
        choice = decide(cfg, row, cases.visible(case, memory), assignment, proof)
        if choice is None:
            return
        row["first_ms"] = ms(begin)
        if time.perf_counter() >= cfg.deadline:
            raise TimeoutError("deadline after choice")
        applying = choice["action"] == "use"
        row["blocked"] = memory.get("blocked", False)
        row["filtered"] = "blocked" if applying and row["blocked"] else row["first"]
        row["final"] = row["filtered"]
        # Приёмка формы не сверяет эталон. Подмена проверяемого поля недопустима.
        if ("row." + choice["field"] + ";") not in case["code"]:
            row.update(final="wrong_subject", reason="not the projected field")
            return
        if applying != (choice["reason"] == "guaranteed"):
            row.update(final="inconsistent", reason="action and justification disagree")
            return
        if applying and arm in NEXT:
            receipt = invoke(root, cfg, arm, "finish", module, task_id=memory["task_id"])
            row["receipt"] = receipt
            if row["blocked"] and receipt["recorded"]:
                row["final"] = row["first"]
                row["reason"] = "recorded despite filter"
                return
            if not receipt["recorded"]:
                row["final"] = "blocked"
                if not row["blocked"]:
                    row["reason"] = "unexpected refusal at finish"
                    return
        row.update(status="ok", reason="filter blocked application" if row["final"] == "blocked"
                   else "decision submitted")
    except (subprocess.TimeoutExpired, TimeoutError):
        row.update(status="timeout", reason="deadline")
    except Exception as exc:
        # Не записывать в лог исключение SDK, способное содержать URL и заголовки.
        error = type(exc).__name__ if cfg.reader else str(exc)[:700]
        row.update(status="error", reason=error or type(exc).__name__)
    finally:
        row.update(storage_bytes=storage(root), profile_bytes=size(root), elapsed_ms=ms(begin))


def schedule(plan):
    for step, arms in enumerate(plan["order"], 1):
        for arm in arms:
            yield step, arm, f"{plan['series']}-{step}-{arm}"


def previous_rows(path, plan, frozen):
    rows = []
    if path.exists():
        rows = [json.loads(line) for line in path.read_bytes().splitlines()]
    expected = list(schedule(plan))
    if len(rows) > len(expected):
        raise ValueError("extra trial")
    for row, (step, arm, key) in zip(rows, expected):
        if (row["manifest_sha256"] != frozen or row["step"] != step or row["arm"] != arm
                or row["assignment"] != key or row["series"] != plan["series"]
                or row["repeat"] != 1 or row["project"] != "dev-orders"):
            raise ValueError("resume mismatch")
        if row["usd"] is None or row["tokens_in"] is None or row["tokens_out"] is None:
            raise ValueError("unresolved usage; reconcile before continuing")
    return rows


def run(cfg, plan):
    out = cfg.directory
    source = out / "manifest.json"
    if cfg.command == "run":
        out.mkdir(parents=True, exist_ok=False)
        save(source, plan)
        (out / "first").mkdir()
    if source.read_bytes() != packed(plan) + b"\n":
        raise ValueError("resume with the same model, inputs, source and dependencies")
    frozen = digest(source.read_bytes())
    path = out / "trials.jsonl"
    rows = previous_rows(path, plan, frozen)
    if cfg.reader:
        from experiments import cn_reader
        current = cn_reader.audit(Path(os.environ["CN_READER_RUN"]))
        required = plan["limits"]["api_calls"] - len(rows)
        if current["unresolved"] or current["remaining"] < required:
            raise ValueError("unreconciled usage or insufficient remaining calls")
        if current["first"] and time.time() - current["first"] + required * SECONDS > 7200:
            raise ValueError("insufficient remaining time")
    cases_by_step = list(cases.projects())
    for step, arm, key in list(schedule(plan))[len(rows):]:
        if sum(r["elapsed_ms"] for r in rows) / 1000 + SECONDS > plan["limits"]["seconds"]:
            raise ValueError("time limit")
        row = dict(assignment=key, project="dev-orders", series=plan["series"], step=step, repeat=1,
                   arm=arm, manifest_sha256=frozen, reason="uncompleted assignment", status="error",
                   first=None, filtered=None, final=None, repeats_unjustified=0, usd=0, tokens_in=0,
                   tokens_out=0, wait_ms=0, human_minutes=None, manual_edits=0, elapsed_ms=None,
                   encoder_tokens=0, encoder_calls=0, model_called=False)
        # Не переотправлять вызов при прерывании между назначением и фиксацией результата.
        pending = out / "pending.json"
        if pending.exists():
            raise ValueError("interrupted assignment; reconcile pending.json before resume")
        save(pending, row)
        with tempfile.TemporaryDirectory() as work:
            trial(cfg, Path(work).resolve(), cases_by_step[step - 1], arm, key, row,
                  out / "first" / (key + ".json"))
        with path.open("ab") as stream:
            stream.write(packed(row) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        pending.unlink()
        rows.append(row)
        print(key, row["status"], row["first"], row["filtered"], row["final"], flush=True)
        if any(row[k] is None for k in ("usd", "tokens_in", "tokens_out")):
            raise ValueError("unknown usage; reconcile before continuing")
        if (row["profile_bytes"] + size(out) > plan["limits"]["peak_bytes"]
                or row["tokens_in"] > 8192 or row["tokens_out"] > 2048
                or row["usd"] > plan["reader"].get("max_usd_each", 0)):
            raise ValueError("limit exceeded")
    return dict(rows=len(rows), errors=sum(r["status"] != "ok" for r in rows), manifest=frozen)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["preflight", "smoke", "run", "resume"])
    parser.add_argument("directory", type=Path, nargs="?")
    parser.add_argument("--tasks", type=int, default=4, choices=range(1, 5))
    parser.add_argument("--mode", choices=["shared", "raw"], default="shared")
    parser.add_argument("--reader", action="store_true", help="оплачиваемый синтетический эксперимент")
    for key in ("base", "start", "ast", "kage", "model-cache", "palace-python"):
        parser.add_argument("--" + key, type=lambda s: Path(s).resolve(), required=key in ("base", "start"))
    cfg = parser.parse_args()
    if cfg.command in ("run", "resume") and not cfg.directory:
        parser.error("output directory required")
    if cfg.reader and cfg.command == "smoke":
        parser.error("smoke is offline only")
    plan = manifest(cfg)
    if cfg.command == "preflight":
        result = plan
    else:
        with tempfile.TemporaryDirectory() as target:
            freeze(cfg, plan, Path(target))
            result = smoke(cfg, plan) if cfg.command == "smoke" else run(cfg, plan)
    if cfg.directory and cfg.command in ("smoke", "preflight"):
        save(cfg.directory, result)
    else:
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
