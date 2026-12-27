"""Replay both reader tracks from immutable assignments, response files and observed transport."""
from collections import defaultdict
from datetime import datetime
from math import ceil
import re
from statistics import median

from . import arm_a, arm_c, metered
from .arm_c.checks import recover, require
from .arm_c.dialog import read_ack
from .files import ROOT, MODEL, dump, jsonl, read, ref, rows, sha
from .paired import aggregate
from .readers import RAW, REG, TRAIN, jobs, answers, score_a, script, source, training

KEYS = ("family", "event", "repeat")
A_STAGES = ["donor", "calibration", "transfer"]
C_STAGES = ["instrument", "metered", "context", "known"]


def layout(stage):
    return rows(REG / f"{stage}-assignments.jsonl")


def confirm_plan(stage, records):
    def index(row):
        return tuple(row[k] for k in (*KEYS, "arm", "session_id", "track", "split", "assignment"))

    planned = layout(stage)
    needed = {index(r) for r in planned}
    if len(needed) != len(planned) or len(needed) != len(records) or {index(r) for r in records} != needed:
        raise ValueError(f"{stage}: duplicate, omitted or misplaced observation")
    return len(needed)


def verify_api(folder, turn, receipt):
    payload = folder / f"api-{turn}.json"
    packet = read(payload)
    intro, reply, follow = [(folder / p).read_bytes().decode() for p in ("1.txt", "1.json", "2.txt")]
    expected = metered.request(intro) if turn == 1 else metered.request(intro, reply, follow)
    if (packet != expected or sha(payload) != receipt["request_hash"] or sha(expected) != sha(payload)
            or receipt["request_bytes"] != payload.stat().st_size or receipt["http"] != 200
            or not re.fullmatch(re.escape(MODEL)+r"(-\d{4}-\d\d-\d\d)?", receipt["model"])
            or receipt["effort"] != "xhigh" or receipt["tier"] != "default"):
        raise ValueError("Metered configuration or input mismatch")
    u = receipt["usage"]
    if u["input_tokens"] <= 0 or u["output_tokens"] > expected["max_output_tokens"]:
        raise ValueError("Missing or excessive tokens")
    cost = metered.usage_cost(u)
    reserve = metered.LEDGER / f"{folder.name}-{turn}.reserve"
    cap = read(reserve)
    if (cap["ceiling"] != metered.bound(expected) or cost != read(reserve.with_suffix(".accounted"))
            or cap["before"] + cap["ceiling"] > metered.LIMIT or cap["request_hash"] != sha(payload)
            or cost["conservative_usd_micro"] > cap["ceiling"]):
        raise ValueError("Unaccounted API allocation")
    return cost


def session_row(job):
    sid, api = job["session_id"], job["api"]
    folder = RAW / sid
    answers(job)
    stamps = []
    for t in (1, 2):
        receipt = read(folder / f"receipt-{t}.json")
        if (receipt["reply_bytes"] != (folder / f"{t}.json").stat().st_size
                or receipt["input_bytes"] != (folder / f"{t}.txt").stat().st_size):
            raise ValueError("Wrong length")
        if api:
            receipt.update(verify_api(folder, t, receipt))
        else:
            if (sha(folder / f"invite-{t}.txt") != sha(script(sid, t))
                    or receipt["invite_hash"] != sha(script(sid, t))):
                raise ValueError("Unregistered participant invitation")
        stamps.append(receipt)
    start, end = ("sent", "finished") if api else ("delivered", "received")
    elapsed = "latency_ms" if api else "queue_inclusive_ms"
    if (any(r[elapsed] < 0 or r[start] > r[end] for r in stamps)
            or stamps[0][end] > stamps[1][start]):
        raise ValueError("Follow-up before response")
    cost = {}
    if api:
        usage = [r["usage"] for r in stamps]
        cost = dict(input_tokens=sum(u["input_tokens"] for u in usage),
                    output_tokens=sum(u["output_tokens"] for u in usage),
                    cached_input=sum(u["input_tokens_details"]["cached_tokens"] for u in usage),
                    reasoning_output=sum(u["output_tokens_details"]["reasoning_tokens"] for u in usage),
                    conservative_usd_micro=sum(r["conservative_usd_micro"] for r in stamps),
                    estimated_usd_micro=sum(r["estimated_usd_micro"] for r in stamps)
                    if all(r["estimated_usd_micro"] is not None for r in stamps) else None,
                    complete=all(r["status"] == "completed" for r in stamps),
                    response_ids=[r["call_hash"] for r in stamps],
                    request_bytes=sum(r["request_bytes"] for r in stamps),
                    response_bytes=sum(r["response_bytes"] for r in stamps))
    else:
        cost = dict(input_tokens=None, output_tokens=None, cached_input=None, reasoning_output=None,
                    estimated_usd_micro=None, reason="collaboration returns no token usage or API bill")
    record = dict(stage=job["stage"], arm=job["arm"], session_id=sid, repeat=job["repeat"],
                  start=stamps[0][start], finish=stamps[1][end], turns=2, raw_ref=ref(folder),
                  wait_ms=sum(s[elapsed] for s in stamps), waiting_basis=elapsed,
                  first_wait_ms=stamps[0][elapsed], last_wait_ms=stamps[1][elapsed],
                  wait_between_ms=(datetime.fromisoformat(stamps[1][start]) -
                                   datetime.fromisoformat(stamps[0][end])).total_seconds()*1000,
                  prep_ms=read(folder / "prep.json")["prep_ms"],
                  prompt_bytes=sum(s["input_bytes"] for s in stamps),
                  reply_bytes=sum(s["reply_bytes"] for s in stamps),
                  input_hashes=[s["input_hash"] for s in stamps], **cost)
    if api:
        record["live_prep_ms"] = sum(s["prep_ms"] for s in stamps)
    else:
        record["followup_prep_ms"] = read(folder / "followup.json")["prep_ms"]
    return record


def paid_ledger(sessions):
    ids, calls = set(), []
    for session in sessions:
        if session["input_tokens"] is None:
            continue
        sid = session["session_id"]
        for turn, response_id in enumerate(session["response_ids"], 1):
            require(response_id not in ids, "Повтор регистрации одной выдачи")
            ids.add(response_id)
            ticket = metered.LEDGER / f"{sid}-{turn}.reserve"
            calls.append((read(ticket), read(ticket.with_suffix(".accounted"))))
    amount = 0
    quote = 0
    for reservation, cost in sorted(calls, key=lambda x: x[0]["utc"]):
        require(reservation["before"] == amount, "Не восстановлена очередь резерва")
        amount += cost["conservative_usd_micro"]
        pay = cost["estimated_usd_micro"]
        if quote is not None:
            quote = None if pay is None else quote + pay
    require(len(calls) == len(list(metered.LEDGER.glob("*.reserve"))) == len(list(
            metered.LEDGER.glob("*.accounted"))) and amount == metered.reserved() <= metered.LIMIT,
            "Неполная стоимость или перерасход")
    return dict(limit_usd=10, calls=len(calls), conservative_usd=amount / 1e6,
                usage_estimate_usd=None if quote is None else round(quote / 1e6, 8),
                source=metered.PRICE_URL, billing_statement=False,
                **{k: sum(s[k] for s in sessions if s["input_tokens"] is not None)
                   for k in ("input_tokens", "output_tokens", "cached_input", "reasoning_output")})


def read_c(job, receipt):
    folder = RAW / job["session_id"]
    reply, decision = (b.decode("utf-8-sig", "replace") for b in answers(job))
    trace = read(folder / "transport.json")
    batch = source(job, "c_graphs")
    by_task = source(job, "c_key")
    setting = dict(arm=job["arm"], budget=job["budget"], unit="estimate",
                   scenario="known" if job["stage"] == "known" else "late")
    nodes = recover(batch, setting, trace, live=True)
    require([sha(m["text"]) for m in trace["inputs"]] == receipt["input_hashes"]
            and trace["ack"] == reply, "Не совпали реальные сообщения и транспорт")
    require((trace["state"] == "invalid") == (not read_ack(reply)), "Неверная интерпретация первого ответа")
    require([r["event"] for r in batch] == read(folder / "plan.json")["order"], "Порядок пакета изменён")
    if job["stage"] != "instrument":
        preview = read(folder / "preview.json")
        require(preview["text_hash"] == job["first_hash"] and preview["frame"] == trace["frames"][0],
                "Смена превью")
    receipt.update(transport_bytes=trace["wire_bytes"], server_calls=len(trace["frames"]),
                   estimated_input=trace["estimated_input"],
                   client_processing_ms=trace["preparation_ms"] + trace["followup_ms"],
                   decoded_bytes=sum(frame["decoded_bytes"] for frame in trace["frames"]))
    results = arm_c.score_delivery(batch, by_task, job["arm"], decision, job["budget"],
                                   receipt["input_tokens"], trace, nodes)
    for task, row in enumerate(results, 1):
        m = row["metrics"]
        if not receipt.get("complete", True):
            m["success"], row["status"] = 0, "incomplete"
        family, event, rep = row["family"], row["event"], job["repeat"]
        row.update(track="C", session_id=job["session_id"], split=job["split"], task=task, repeat=rep,
                   assignment=sha([job["session_id"], family, event, rep])[:20], scenario=setting["scenario"],
                   input_hash=job["first_hash"], raw_ref=ref(folder),
                   oracle_ref=f"corpus/oracle/{job['split']}/c_key.jsonl#{family}/{event}")
    return results


def describe(values):
    return {"median": median(values), "p95": sorted(values)[ceil(.95 * len(values))-1],
            "n": len(values), "sum": sum(values)}


def summarize_c(stage, records, sessions, out):
    groups = defaultdict(dict)
    for row in records:
        key = tuple(row[k] for k in KEYS)
        groups[row["arm"]][key] = row["metrics"]
    methods, effects = {}, {}
    candidate = groups["combined"]
    for arm, values in groups.items():
        subset = [s for s in sessions if s["arm"] == arm]
        success = sum(m["success"] for m in values.values())
        paid = subset[0]["input_tokens"] is not None
        tokens = sum(s["input_tokens"] for s in subset) if paid else None
        metrics = dict(success=success, n=len(values), sessions=len(subset), rate=success / len(values),
                       critical=sum(m["critical"] for m in values.values()),
                       delivered=sum(m["delivered"] for m in values.values()),
                       overflow=sum(m["overflow"] for m in values.values()),
                       stops=sum(m["action"] == "stop" for m in values.values()),
                       incomplete=len([m for m in values.values() if m["action"] is None]),
                       per_family={family: sum(v["success"] for k, v in values.items() if k[0] == family)
                                   for family in sorted({k[0] for k in values})},
                       per_repeat={rep: sum(v["success"] for k, v in values.items() if k[2] == rep)
                                   for rep in sorted({k[2] for k in values})},
                       input_tokens=tokens, input_tokens_per_success=tokens/success if tokens and success else None,
                       estimated_input=sum(s["estimated_input"] for s in subset),
                       transport_bytes=sum(s["transport_bytes"] for s in subset),
                       decoded_bytes=sum(s["decoded_bytes"] for s in subset),
                       waiting_ms=describe([s["wait_ms"] for s in subset]),
                       processing_ms=describe([s["client_processing_ms"] for s in subset]),
                       output_tokens=sum(s["output_tokens"] for s in subset) if paid else None)
        methods[arm] = metrics
        if arm == "combined":
            continue
        paired = []
        for key in sorted(candidate):
            a, b = candidate[key], values[key]
            paired.append(dict(**dict(zip(KEYS, key)), candidate=a["success"], control=b["success"],
                               candidate_critical=a["critical"], control_critical=b["critical"]))
        path = out / f"observed-{arm}.jsonl"
        jsonl(path, paired)
        effects[arm] = aggregate("C", REG / f"{stage}-pairs.jsonl", path)
    contrasts = {}
    if {"combined", "dialog", "codec", "native"} <= methods.keys():
        for field in ("rate", "transport_bytes", "input_tokens"):
            if methods["combined"][field] is None:
                continue
            joint, dialog, codec, base = [methods[k][field] for k in ("combined", "dialog", "codec", "native")]
            contrasts[field] = dict(dialog_vs_native=dialog-base, codec_vs_native=codec-base,
                                    combined_vs_dialog=joint-dialog, combined_vs_codec=joint-codec,
                                    interaction=joint-dialog-codec+base)
    return dict(stage=stage, primary=effects["target"], comparisons=effects, methods=methods,
                factorial=contrasts, equality=equal_inputs(sessions))


def equal_inputs(sessions):
    groups = defaultdict(list)
    for s in sessions:
        folder = RAW / s["session_id"]
        if s["input_tokens"] is not None:
            pair = tuple(sha(folder / f"api-{turn}.json") for turn in (1, 2))
        else:
            pair = (*s["input_hashes"], sha(folder / "1.json"))
        groups[pair].append(s["session_id"])
    return [members for members in groups.values() if len(members) > 1]


def native_estimates(stage):
    """Считается отдельно на текстах файлов; не реконструкция внутреннего контекста."""
    from .meter import estimate
    report = []
    for job in jobs(stage):
        if job["api"]:
            raise ValueError("use the provider's meter")
        folder = RAW / job["session_id"]
        parts = {}
        for turn, key in [(1, "initial"), (2, "followup")]:
            for ext, label in (("txt", "prompt"), ("json", "answer")):
                data = (folder / f"{turn}.{ext}").read_bytes()
                parts[key + "_" + label] = dict(sha256=sha(data),
                                               tokens=estimate(data.decode("utf-8-sig", "replace")))
        report.append(dict(session_id=job["session_id"], arm=job["arm"], encoding="o200k_base",
                           measurement="local_file_contents_only", counts=parts))
    return report


def replay_stage(stage, out, *, fixed=None):
    """Сформировать итоговые таблицы только из первых попыток."""
    dest = out / stage
    roster = jobs(stage)
    sessions = [session_row(job) for job in roster]
    if len({s["session_id"] for s in sessions}) != len(roster):
        raise ValueError("Repeated session")
    if stage in A_STAGES:
        records = score_a(stage)
        confirm_plan(stage, records)
        if stage == "donor":
            require(training(records) == read(TRAIN), "Не восстановлен профиль донора")
            summary = dict(events=len(records) // 3, initial=sum(r["metrics"]["first_success"] for r in records),
                           correct=sum(r["metrics"]["success"] for r in records), n=len(records))
            dump(dest / "summary.json", summary)
        else:
            control = arm_a.choose_control(records) if stage == "calibration" else fixed
            summary = arm_a.export(records, control, dest)
            for name, effect in summary["comparisons"].items():
                checked = aggregate("A", REG / f"{stage}-pairs.jsonl", dest / f"observed-{name}.jsonl")
                require(abs(checked["macro"] - effect["effect"]) < 1e-12, "Ошибка парного анализа A")
    else:
        records = [row for job, note in zip(roster, sessions, strict=True) for row in read_c(job, note)]
        confirm_plan(stage, records)
        # Different sessions may finish at different times. No target is sent early.
        if stage in ("metered", "instrument", "context"):
            receipts = [[read(RAW / j["session_id"] / f"receipt-{n}.json") for j in roster] for n in (1, 2)]
            start, end = ("sent", "finished") if roster[0]["api"] else ("delivered", "received")
            require(max(r[end] for r in receipts[0]) <= min(r[start] for r in receipts[1]),
                    "Цель раскрыта до конца общей фазы превью")
        summary = summarize_c(stage, records, sessions, dest)
        dump(dest / "summary.json", summary)
        jsonl(dest / "critical.jsonl", [row for row in records if row["metrics"]["critical"]])
    jsonl(dest / "records.jsonl", records)
    jsonl(dest / "sessions.jsonl", sessions)
    return summary, sessions
