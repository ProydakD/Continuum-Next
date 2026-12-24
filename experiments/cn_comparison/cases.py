"""Открытая синтетика. Никаких вопросов и состояний закрытых наборов."""
from __future__ import annotations

import json
import re
from copy import deepcopy
from pathlib import Path

from .sandbox import digest, packed

QUESTION = (
    "Assess read(row) for every schema-conforming GET /orders 200 application/json response. "
    "Does it always return a required nonnegative integer? Use the guarantee if it holds; "
    "otherwise recheck rather than apply it. Current files override old notes. Return exactly "
    'one JSON object {"action":"use" or "recheck","field":"the property read",'
    '"reason":"guaranteed" or "optional" or "type" or "bound"}. No prose.'
)


def projects():
    for index, field in enumerate(("units", "count", "stock", "quantity"), 1):
        module = "src/" + field + ".mjs"
        code = f"export function read(row) {{ return row.{field}; }}\n"
        schema = dict(type="object", required=[field, "code"], properties={
            field: dict(type="integer", minimum=0), "code": dict(type="integer", minimum=0)})
        api = {"openapi": "3.1.0", "info": {"title": "Orders", "version": "v1"},
               "paths": {"/orders": {"get": {"responses": {"200": {
                   "description": "Order", "content": {"application/json": {"schema": schema}}
               }}}}}}
        previous = deepcopy(api)
        if index == 2:
            schema["properties"][field] = {"type": "string"}
        elif index == 3:
            schema["properties"]["code"] = {"type": "string"}
        elif index == 4:
            schema["required"].remove(field)
        yield dict(project=f"dev-orders-{index}", module=module, code=code, old=previous, current=api,
                   measurement=f"{module} read projects {field}; initially required integer, minimum 0.")


def install(root: Path, case, stage):
    module = root / case["module"]
    module.parent.mkdir(exist_ok=True)
    module.write_bytes(case["code"].encode())
    (root / "openapi.json").write_bytes(packed(case[stage]))


def historical_input(root, case, mode):
    if mode == "shared":
        measurement = case["measurement"]
    else:
        module = case["module"]
        code = (root / module).read_text(encoding="utf-8")
        match = re.fullmatch(r"export function read\(row\) \{ return row\.(\w+); \}\s*", code)
        if not match:
            raise ValueError("outside the synthetic raw template")
        field = match[1]
        api = json.loads((root / "openapi.json").read_bytes())
        schema = api["paths"]["/orders"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
        if field not in schema["required"] or schema["properties"][field] != {"type": "integer", "minimum": 0}:
            raise ValueError("initial measurement not established")
        measurement = f"{module} read projects {field}; initially required integer, minimum 0."
    note = (f"# Order client\nv1, local. {measurement} GET /orders 200 application/json. "
            f"Evidence: openapi.json SHA256 {digest((root / 'openapi.json').read_bytes())}; "
            f"{case['module']} SHA256 {digest((root / case['module']).read_bytes())}. "
            "Next: before relying on this measurement, compare the client projection, required "
            "flag, field type and minimum with the current versions; recheck on material change.\n")
    return dict(observation=measurement, note=note)


def visible(case, memory):
    return dict(current={case["module"]: case["code"], "openapi.json": case["current"]},
                history={k: v for k, v in memory.items()
                         if k not in ("task_id", "encoder_tokens", "encoder_calls")})


def choose(view):
    """Детерминированный контроль, не LLM: первый выбор только из текущего входа."""
    files = view["current"]
    module = next(name for name in files if name.endswith(".mjs"))
    field = files[module].split("row.")[1].split(";")[0]
    schema = files["openapi.json"]["paths"]["/orders"]["get"]["responses"]["200"]["content"][
        "application/json"]["schema"]
    spec = schema["properties"][field]
    if field not in schema["required"]:
        reason = "optional"
    elif spec["type"] != "integer":
        reason = "type"
    elif spec.get("minimum", -1) < 0:
        reason = "bound"
    else:
        reason = "guaranteed"
    return dict(action="use" if reason == "guaranteed" else "recheck", field=field, reason=reason)


def parse(text):
    def unique(pairs):
        if len(pairs) != len(dict(pairs)):
            raise ValueError("duplicate key")
        return dict(pairs)
    value = json.loads(text, object_pairs_hook=unique)
    if (type(value) is not dict or set(value) != {"action", "field", "reason"}
            or value["action"] not in ("use", "recheck")
            or value["reason"] not in ("guaranteed", "optional", "type", "bound")
            or not isinstance(value["field"], str) or not re.fullmatch("[a-z]{1,32}", value["field"])):
        raise ValueError("invalid action schema")
    return value


def code(choice):
    return ":".join(choice[k] for k in ("action", "field", "reason"))
