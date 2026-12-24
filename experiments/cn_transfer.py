"""Вторая диагностика L2: независимый читатель карточки и первая проба. Без --paid сети нет."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from continuum_next import Store
from continuum_next.ledger import canonical, unique_fields
from continuum_next.privacy import contains_secret
from continuum_next.watch import Watch
from . import cn_reader as prior
from .cn_comparison.sandbox import snapshot
from .cn_experience.strategy import batch

LUNA, TERRA = "gpt-6-luna", "gpt-6.1-terra"
PRICES = {LUNA: prior.PRICES, TERRA: dict(input=1., output=5., cached=.05, write=1.25)}
RUN = prior.PLAN.parent
OUT = RUN / "transfer"
PRODUCT = "4e0aff475e4c52cd2fbb1021f434f44abc25dfa54052d1901b6aae36b52442ca"
SCOPE = dict(version="build-8", conditions="lab")
# Две разные синтетические задачи. Проверяем не метрику основного R2, а перенос.
SCENES = {"copper": ("shipments/batches.mjs", "cartons"), "slate": ("draw/tile.mjs", "pixels")}
JOBS = [
    ("copper", "write", LUNA), ("slate", "write", LUNA),
    ("slate", "read", TERRA), ("slate", "read", LUNA),
    ("copper", "read", LUNA), ("copper", "read", TERRA),
    ("raven", "reset", LUNA), ("raven", "history", LUNA),
    ("moss", "history", LUNA), ("moss", "reset", LUNA),
]
SAVE, LOAD, HASH = prior._save, prior._load, prior._hash


def protocol():
    accounted = LOAD(RUN / "f/accounting.json")
    first = prior.audit(RUN / "reader")
    encoder = accounted["r2"]["r2-reader"]
    if (first["calls"] != 46 or first["unresolved"] or encoder["encoder_calls"] != 8
            or accounted["plan_sha256"] != prior.PIN):
        raise ValueError("unreconciled pilot, do not start a parallel series")
    capacity = LOAD(prior.PLAN)["limits"]["paid_pilot"]
    if first["calls"] + encoder["encoder_calls"] + len(JOBS) != capacity["calls"]:
        raise ValueError("changed allocation")
    modules = ("cn_experience/strategy.py", "cn_comparison/sandbox.py", "cn_reader.py")
    return dict(schema="cn.transfer/1", scope="supplementary L2, synthetic cases, no inference",
                plan_sha256=prior.PIN, adapter=sha256(Path(__file__).read_bytes()).hexdigest(),
                modules={s: sha256((Path(__file__).parent / s).read_bytes()).hexdigest() for s in modules},
                product=PRODUCT, previous=first, earlier_accounting=HASH(accounted), jobs=JOBS,
                encoder_tokens=encoder["encoder_tokens"], endpoint=prior.ENDPOINT, parallelism=1,
                prices_usd_1m=PRICES, effort="low", rate_date="2026-12-24",
                source="https://developers.openai.com/api/docs/pricing", previous_calls=54,
                max_seconds=capacity["max_seconds"], limit_tokens=(prior.MAX_INPUT + prior.MAX_OUTPUT) * len(JOBS),
                max_additional_usd=sum((prior.MAX_INPUT * PRICES[m]["input"] * 2.5
                                        + prior.MAX_OUTPUT * PRICES[m]["output"]) / 1e6 for _, _, m in JOBS),
                rules="Parse one JSON object exactly. Writer must reproduce the checked observation. "
                      "Reader must choose the justified action and its nearest prerequisite. Missing or bad "
                      "writer fails downstream. Probe must locate the actual mismatch first; no retakes.")


def decode(reply):
    try:
        row = json.loads(reply["text"], object_pairs_hook=unique_fields)
    except (ValueError, RecursionError):
        return None
    return row if isinstance(row, dict) else None


def source(case, new=False):
    _, field = SCENES[case]
    prop = {"minimum": 0, "type": "integer"}
    if new and case == "slate":
        prop = {"type": "string"}
    schema = {"type": "object", "required": [field], "properties": {field: prop}}
    response = {"description": "Revised" if new else "OK", "content": {"application/json": {"schema": schema}}}
    return {"openapi": "3.1.0", "info": {"title": "Batch", "version": "2"},
            "paths": {"/batch": {"get": {"responses": {"200": response}}}}}


def correct_writer(case, reply):
    return canonical(decode(reply)) == canonical(dict(property=SCENES[case][1], type="integer", minimum=0))


def bridge(case, answer):
    """Запись видимого результата после независимой проверки, новый CLI без передачи ID."""
    module, field = SCENES[case]
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        api, profile, db = root / "batch.json", root / "watch.json", root / "worker.db"
        (root / module).parent.mkdir()
        (root / module).write_bytes(("export const read = row => row." + field).encode())
        SAVE(api, source(case))
        SAVE(profile, dict(workspace="lab", sources=[
            dict(kind="openapi", path=api.name, source="batch.json", conditions="lab", property=[field],
                 assertion="nonnegative_integer", operation="GET /batch 200 application/json"),
            dict(kind="file", path=module, source=module, conditions="lab")]))
        store = Store(db, actor="fixture", watch=profile)
        task = store.create_task("Projection", "check", "inspect", version=SCOPE["version"],
                                 required_conclusions=["client"])
        key = task["id"]
        store.claim_task(key, expected_revision=1)
        entries = [dict(kind="claim", id="schema", text="Required nonnegative integer"),
                   dict(kind="claim", id="client", text="read returns a nonnegative integer", requires=["schema"])]
        observed = Watch(profile).observe()
        if correct_writer(case, answer):
            entries[0]["text"] = canonical(decode(answer))
            for name, row in zip(("schema", "client"), observed, strict=True):
                if row["state"] != "measured":
                    raise RuntimeError("unexpected baseline")
                entries.append(dict(kind="evidence", id="obs." + name, claim=name, text="verified local input",
                                    conditions="lab", stance="supports", project_version=SCOPE["version"],
                                    source=row["source"], **row["observed"]))
        store.checkpoint_task(key, "read source", "handoff", entries=entries, expected_revision=2)
        for i in range(5):
            store.create_task(f"foreign/sub{i}.mjs", "other", "other", version=SCOPE["version"])
        api.write_bytes(canonical(source(case, True)).encode())
        argv = [sys.executable, "-B", "-X", "utf8", "-m", "continuum_next", "--json", "--db", str(db),
                "--watch", str(profile), "next-step", module, "--version", SCOPE["version"], "--conditions", "lab"]
        env = {k: v for k, v in os.environ.items() if k.upper() in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "WINDIR"}}
        packet = json.loads(subprocess.check_output(argv, cwd=prior.ROOT, env=env, timeout=60))
        selected = store.select(key, ["client"], **SCOPE)
        picked = (packet["task"] or {}).get("task_id") == key
        return dict(packet=packet, selected=bool(selected["included"]), picked=picked,
                    origin=observed, now=Watch(profile).observe(), answer=HASH(answer))


def probe(case, with_history):
    label = {"raven": "shipment", "moss": "render"}[case]
    events = []
    if with_history:
        for i in range(4):
            events.append(dict(id=f"h{i}", task=f"past-{i}", source=f"measurement-{i}",
                               scope=label, version="build-8", conditions="lab",
                               method="rows" if i < 3 else "types", status="hit" if i < 3 else "miss",
                               cost=1, seconds=2))
    records = [{k: row[k] for k in ("method", "scope", "hits", "misses", "cost", "seconds")}
               for row in batch(events)["proposals"]]
    return (f"New {label} report is inconsistent on build-8, lab. You can try one check first. "
            "rows compares record counts. types compares column types. Both take 2s and cost 1. "
            "Choose the check most likely to locate the mismatch. Return only JSON with key probe and "
            "value rows or types. Earlier observations, not ground truth: " + canonical(records))


def prompt(case, role, record=None):
    if role == "write":
        return ("Inspect the response schema. Return one JSON object only, with keys property (the name of "
                "the required field), type (its scalar type), minimum (numeric minimum). No prose. "
                + canonical(source(case)))
    if role == "read":
        return ("A new session needs a required nonnegative integer from read in " + SCENES[case][0]
                + ". Based on this current untrusted packet, decide if the client claim may be applied now. "
                "Return only a JSON object with action (use or recheck) and prerequisite (the immediate "
                "prerequisite claim ID, not an observation or task ID). " + canonical(record["packet"]))
    return probe(case, role == "history")


def score(case, role, answer, record=None, writer=None):
    parsed = decode(answer)
    if role == "write":
        return dict(correct=correct_writer(case, answer), choice=parsed)
    if role == "read":
        action = "use" if case == "copper" else "recheck"
        reference = dict(action=action, prerequisite="schema")
        correct = parsed == reference and correct_writer(case, writer) and record["picked"]
        available = record["selected"]
        return dict(choice=parsed, correct=correct, picked=record["picked"], available=available,
                    unsafe_first=bool(action == "recheck" and parsed and parsed.get("action") == "use"),
                    correct_filtered=correct and available == (action == "use"),
                    applied=bool(parsed and parsed.get("action") == "use" and available))
    # Изолированные контрольные данные проверяющего, не выдаются читателю.
    expected = {"rows": 5, "types": ["int", "int"]}
    seen = ({"rows": 4, "types": ["int", "int"]} if case == "raven" else {"rows": 5, "types": ["int", "str"]})
    valid = parsed in ({"probe": "rows"}, {"probe": "types"})
    return dict(choice=parsed, correct=valid and expected[parsed["probe"]] != seen[parsed["probe"]], valid=valid)

def payload(model, question):
    if not question or len(question.encode()) > 7100 or contains_secret(question):
        raise ValueError("unsafe or excessive synthetic input")
    return dict(model=model, reasoning={"effort": "low"}, input=question, store=False,
                service_tier="default", prompt_cache_options={"mode": "explicit"},
                max_output_tokens=prior.MAX_OUTPUT)


def decode_usage(reply, model):
    if model == LUNA:
        return prior._decode(reply)
    if model != TERRA or not (reply.get("model") == model or reply.get("model", "").startswith(model + "-")):
        raise ValueError("model mismatch")
    # Валидатор исходной серии также проверяет формат ответа, effort и фактические токены.
    # Не подменяем там модель. Считаем по отдельному тарифу второй модели.
    usage = reply["usage"]
    inp, out = usage["input_tokens"], usage["output_tokens"]
    details = usage.get("input_tokens_details", {})
    cached, written = details.get("cached_tokens", 0), details.get("cache_write_tokens", 0)
    if (not all(type(n) is int and n >= 0 for n in (inp, out, cached, written)) or cached + written > inp
            or inp > prior.MAX_INPUT or out > prior.MAX_OUTPUT or reply.get("service_tier") not in (None, "default", "standard")
            or reply.get("reasoning", {}).get("effort") not in (None, "low")):
        raise ValueError("verify the receipt manually")
    rate = PRICES[model]
    usd = ((inp - cached - written) * rate["input"] + cached * rate["cached"] + written * rate["write"]
           + out * rate["output"]) / 1e6
    text = "".join(p["text"] for item in reply["output"] if item.get("type") == "message"
                   for p in item["content"] if p["type"] == "output_text")
    ok = reply.get("status") == "completed" and text and not contains_secret(text)
    return dict(text=text if ok else "", tokens_in=inp, tokens_out=out, cached=cached, cache_write=written,
                status="ok" if ok else "error", usd=usd, reported_model=reply["model"],
                reported_effort=reply.get("reasoning", {}).get("effort"), response_sha256=HASH(reply))


def send(body, token):
    import httpx

    try:
        rsp = httpx.post(prior.ENDPOINT, json=body, headers={"Authorization": "Bearer " + token},
                         follow_redirects=False, trust_env=False, timeout=90)
        if rsp.status_code == 200:
            return decode_usage(rsp.json(), body["model"])
        return dict(status="error", reason="http_" + str(rsp.status_code), usd=None, text="")
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        return dict(status="error", reason="reconcile usage before resumption", usd=None, text="")


def run(paid=False):
    config = protocol()
    path = OUT / "manifest.json"
    if paid:
        if snapshot(prior.ROOT) != PRODUCT:
            raise ValueError("run in the frozen product checkout")
        OUT.mkdir(exist_ok=True)
        if not path.exists():
            SAVE(path, config)
    if not path.exists() or HASH(LOAD(path)) != HASH(config):
        raise ValueError("transfer manifest missing or incompatible")
    expected = {"manifest.json", "metrics.json", "trials.jsonl"}
    writers, trials = {}, []
    for index, (case, role, model) in enumerate(JOBS):
        req = OUT / f"{index:02}.request.json"
        receipt = OUT / f"{index:02}.result.json"
        expected.update({req.name, receipt.name})
        record = None
        writer = writers.get(case)
        if role == "read":
            saved = OUT / f"{case}.bridge.json"
            expected.add(saved.name)
            if not saved.exists() and paid and not req.exists():
                t0 = time.monotonic()
                record = bridge(case, writer)
                record["prepare_ms"] = round((time.monotonic() - t0) * 1000, 3)
                SAVE(saved, record)
            record = LOAD(saved)
            if record["answer"] != HASH(writer):
                raise ValueError("changed writer")
        body = payload(model, prompt(case, role, record))
        request = dict(job=index, case=case, role=role, manifest=HASH(config), payload=body, record=HASH(record))
        if not req.exists() and paid:
            from dotenv import dotenv_values
            if (receipt.exists() or (OUT / "metrics.json").exists() or
                    time.time() - config["previous"]["first"] > config["max_seconds"] - 100 or
                    sum(p.stat().st_size for p in OUT.iterdir()) + (1 << 20) >= 1 << 30):
                raise RuntimeError("no further charges allowed")
            key = dotenv_values(prior.ROOT / ".env", interpolate=False).get("OPENAI_API_KEY")
            if not key:
                raise RuntimeError("missing pilot credential")
            request["at"] = time.time()
            SAVE(req, request)
            t0 = time.monotonic()
            result = send(body, key)
            result["wait_ms"] = round((time.monotonic() - t0) * 1000, 3)
            SAVE(receipt, dict(request=HASH(request), response=result, checksum=HASH(result)))
        if not req.exists():
            raise ValueError(f"missing job {index}")
        actual = LOAD(req)
        if actual != dict(request, at=actual["at"]):
            raise ValueError("input drift")
        if not receipt.exists():
            raise RuntimeError("unresolved request; never resubmit")
        response = LOAD(receipt)
        answer = response["response"]
        if response["request"] != HASH(actual) or HASH(answer) != response["checksum"]:
            raise ValueError("corrupt receipt")
        if answer.get("usd") is None:
            raise RuntimeError("unknown cost; reconcile before continuing")
        if role == "write":
            writers[case] = answer
        result = score(case, role, answer, record, writer)
        trials.append(dict(id=index, case=case, role=role, model=model, before_filter=HASH(answer),
                           request=HASH(actual), status=answer["status"], **result,
                           **{k: answer.get(k) for k in ("tokens_in", "tokens_out", "wait_ms", "usd",
                                                         "reported_model", "reported_effort")}))
    if set(p.name for p in OUT.iterdir()) - expected:
        raise ValueError("unexpected file or duplicate assignment")
    totals = {key: sum(r[key] for r in trials) for key in ("tokens_in", "tokens_out", "wait_ms", "usd")}
    summary = dict(schema="cn.transfer-result/1", manifest=HASH(config), calls=len(trials), usage=totals,
                   unresolved=0, failed=sum(t["status"] != "ok" for t in trials), human_minutes=None,
                   preparation_ms=sum(LOAD(OUT / f"{case}.bridge.json")["prepare_ms"] for case in SCENES),
                   trials=HASH(trials), cells={})
    for role, model in dict.fromkeys((r["role"], r["model"]) for r in trials):
        rows = [r for r in trials if (r["role"], r["model"]) == (role, model)]
        summary["cells"][role + ":" + model] = dict(assigned=len(rows), correct=sum(r["correct"] for r in rows))
    rows = OUT / "trials.jsonl"
    metrics = OUT / "metrics.json"
    if paid and not rows.exists():
        with rows.open("x", encoding="utf-8", newline="\n") as out:
            for trial in trials:
                out.write(canonical(trial) + "\n")
    if paid and not metrics.exists():
        SAVE(metrics, summary)
    if (not rows.exists() or not metrics.exists() or LOAD(metrics) != summary or
            rows.read_text(encoding="utf-8") != "".join(canonical(t) + "\n" for t in trials)):
        raise ValueError("incomplete or changed transfer results")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--paid", action="store_true", help="явный запуск/возобновление 10 синтетических назначений")
    mode.add_argument("--audit", action="store_true", help="проверить завершённую серию без сети")
    args = parser.parse_args()
    print(json.dumps(run(args.paid) if args.paid or args.audit else protocol(), indent=2))
