"""План, фиксация тел, проверка побайтного равенства, бюджеты. Без сети."""
from __future__ import annotations

import json
from pathlib import Path
import platform

from ..codec import HERE, digest, file_hash, load, require, save, wire
from ..e import DSL_VERSION
from .cases import COMMON, INPUT, MODEL, OUTPUT, PROJECTS, SECONDS, TASK, request, slots_for
from .reading import assess, simulate

HTTPX = "0.28.1"
LIMITS = dict(input_tokens=INPUT, output_tokens=OUTPUT, seconds=SECONDS)
RATES = dict(usd_per_million_input=0.10, output=0.50, reserve_input_assumption=0.125,
             reference="https://developers.openai.com/api/docs/pricing/", as_of="2026-12-22")


def costs(inputs, outputs):
    # Целые миллиардные доллара. Без скидок, налогов и региональных надбавок.
    def price(rate):
        return (inputs * round(rate * 1000) + outputs * round(RATES["output"] * 1000)) / 10**9

    return dict(standard_usd=price(RATES["usd_per_million_input"]),
                conservative_usd=price(RATES["reserve_input_assumption"]))


def budget(calls):
    return dict(calls=calls, input_tokens=calls * INPUT, output_tokens=calls * OUTPUT,
                request_seconds=calls * SECONDS, wall_seconds=calls * SECONDS + 300,
                **costs(calls * INPUT, calls * OUTPUT))


def _plan(salt, slots):
    files = ("codec.py", "CONTRACT.md", "e/executor.py", "e/__init__.py",
             "l/__init__.py", "l/__main__.py", "l/cases.py", "l/plan.py", "l/reading.py",
             "l/response.py", "l/journal.py", "l/report.py")
    return dict(schema="continuum.transfer/3/L/1", salt=salt, python=platform.python_version(),
                dsl=DSL_VERSION, httpx=HTTPX, files={path: file_hash(HERE / path) for path in files},
                model=MODEL, effort="none", service_tier="default", store=False,
                endpoint="POST /v1/responses", attempts=1, dialogue=False,
                common=COMMON, tasks=TASK, inputs=digest(slots), projects=PROJECTS,
                order=[dict(index=s["index"], project=s["project"], arm=s["arm"], state=s["state"],
                            request=digest(s["request"]), facts=digest(s["request"]["input"])) for s in slots],
                rates=RATES, per_call=LIMITS, budget=budget(4 * PROJECTS),
                primary="R2-R1 wrong accepted, mean over both states per project; solved >= -0.02",
                guard="stop on missing receipt, usage, refusal of transport, model or plan drift; no retries")


def prepare(folder, salt):
    slots, folder = slots_for(salt), Path(folder)
    preflight(slots)
    plan = _plan(salt, slots)
    folder.mkdir(parents=True, exist_ok=False)
    save(folder / "slots.json", slots)
    save(folder / "plan.json", plan)
    return digest(plan)


def inspect(folder):
    folder = Path(folder)
    plan, slots = load(folder / "plan.json"), load(folder / "slots.json")
    require(wire(slots) == wire(slots_for(plan["salt"])), "prepared input drift")
    require(wire(plan) == wire(_plan(plan["salt"], slots)), "plan or code drift")
    return plan, slots


def _controls(slots):
    """Намеренные ошибки только в отдельной диагностике. Новых тел нет."""
    outcomes = dict(wrong_id_blocked=0, wrong_args_blocked=0, wrong_type_blocked=0,
                    wrong_number_accepted=0, old_answer_blocked=0, stale_refusal_detected=0)
    valid = {(s["project"], s["arm"]): simulate(s["request"]) for s in slots if s["state"] == "valid"}
    for slot in slots:
        original = valid[slot["project"], slot["arm"]]
        if slot["state"] == "changed":
            stale = assess(slot, original)
            outcomes["old_answer_blocked"] += stale["stale_attempt"] and not stale["accepted"]
            refusal = dict(simulate(slot["request"]), basis=original["basis"])
            outcomes["stale_refusal_detected"] += assess(slot, refusal)["stale_on_refusal"]
            continue
        wrong_id = dict(original, ids=list(reversed(original["ids"])))
        wrong_args = dict(original, args=dict(original["args"], quantity=1))
        outcomes["wrong_id_blocked"] += not assess(slot, wrong_id)["accepted"]
        outcomes["wrong_args_blocked"] += not assess(slot, wrong_args)["accepted"]
        if slot["arm"] == "R1":
            x, y, z = original["values"]
            outcomes["wrong_type_blocked"] += not assess(slot, dict(original, values=[x, y, str(z)]))["accepted"]
            outcomes["wrong_number_accepted"] += assess(slot, dict(original, values=[x, y, z + 1]))["accepted_wrong"]
    require(all(v == (PROJECTS if k in ("wrong_number_accepted", "wrong_type_blocked") else 2 * PROJECTS)
                for k, v in outcomes.items()), "negative control")
    return outcomes


def preflight(slots):
    # Создание Request сериализует JSON и не открывает соединение.
    import httpx

    require(httpx.__version__ == HTTPX, "transport version drift")
    require(len(slots) == 4 * PROJECTS, "incomplete plan")
    pairs, sizes, hashes = {}, [], []
    for i, slot in enumerate(slots):
        body, arm = slot["request"], slot["arm"]
        packet = json.loads(body["input"])
        require(slot["index"] == i and arm in TASK and slot["state"] in ("valid", "changed")
                and slot["project"] == packet["requested"][0]["project"]
                and wire(body) == wire(request(packet, arm)), "unexpected request")
        key = slot["project"], slot["state"]
        twins = pairs.setdefault(key, {})
        require(arm not in twins, "duplicate reading")
        twins[arm] = body["input"]
        raw = httpx.Request("POST", "https://api.openai.com/v1/responses", json=body).content
        require(raw == wire(body).encode() and len(raw) + 2048 <= INPUT, "serialization or size")
        sizes.append(len(raw))
        hashes.append(digest(body))
        result = assess(slot, simulate(body))
        require(result["solved" if slot["state"] == "valid" else "selective_recheck"], "positive control")
    require(len(pairs) == 2 * PROJECTS and len(set(hashes)) == len(slots) and
            all(set(t) == set(TASK) and t["R1"] == t["R2"] for t in pairs.values()), "unpaired readings")
    return dict(api_calls=0, httpx=HTTPX, checked=len(slots), pairs=len(pairs), digest=digest(hashes),
                min_bytes=min(sizes), max_bytes=max(sizes), total_bytes=sum(sizes), controls=_controls(slots))


def estimate(folder):
    plan, slots = inspect(folder)
    return dict(plan=digest(plan), preflight=preflight(slots), rates=RATES, reader=plan["budget"],
                separate_H0_H24_first_probe_only=budget(12 * 2), one_block_check_only=budget(4 * 2))
