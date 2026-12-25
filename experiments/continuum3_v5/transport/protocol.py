"""Замороженные конверты Responses и явная история одного задания."""

import json
import re
from hashlib import sha256
from pathlib import Path
from platform import python_version

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from . import audit_api_sol_v1 as lint

MODELS = lint.MODELS
canonical = lint.canonical
require = lint.require
IDENTITY = {"study", "project", "world", "branch", "role", "repeat", "step"}
FIELDS = IDENTITY | {"phase", "body"}
PHASE_KEYS = {"III": {"text"}, "VI": {"tools", "tool_choice", "parallel_tool_calls"}}


def digest(obj):
    return sha256(canonical(obj)).hexdigest()


def decode(raw):
    def unique_pairs(pairs):
        value = dict(pairs)
        require(len(value) == len(pairs), "duplicate JSON key")
        return value

    value = json.loads(raw, object_pairs_hook=unique_pairs)
    canonical(value)  # Reject NaN, infinity, and invalid UTF-8.
    return value


def environment():
    from importlib.metadata import version
    base = Path(__file__).parent
    files = ("api-profile-sol-v1.json", "audit_api_sol_v1.py", "protocol.py",
             "wire.py", "queue.py", "__main__.py", "pacing.py", "dispatch.py",
             "accounting.py", "standard-2026-12-25.json")
    return {"python": python_version(), "jsonschema": version("jsonschema"),
            "sdk": "stdlib http.client", "endpoint": "https://api.openai.com/v1/responses",
            "sha256": {name: sha256((base / name).read_bytes()).hexdigest() for name in files}}


def nonempty(s):
    return isinstance(s, str) and bool(s.strip())


def matches_model(requested, actual):
    return bool(re.fullmatch(re.escape(requested) + r"(?:-\d{4}-\d{2}-\d{2})?", actual or ""))


def validate_schema(schema):
    # Локальная спецификация: замкнутые объекты, без удалённых ссылок.
    def walk(node):
        if isinstance(node, dict):
            require(not (node.keys() & {"$ref", "$dynamicRef", "$recursiveRef"}),
                    "inline local schema required")
            if node.get("type") == "object" or "properties" in node:
                keys = node.get("properties", {})
                require(node.get("additionalProperties") is False
                        and set(node.get("required", [])) == set(keys),
                        "strict schema: close every object and require all fields")
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    require(isinstance(schema, dict) and schema.get("type") == "object"
            and isinstance(schema.get("properties"), dict), "expected object schema")
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError:
        raise ValueError("invalid JSON Schema") from None
    walk(schema)


def validate_contracts(study, contracts):
    require(study in PHASE_KEYS and isinstance(contracts, dict) and contracts,
            "unknown study or missing contract")
    if study == "III":
        require(len(contracts) == 1, "one III schema per series")
    for phase, contract in contracts.items():
        require(nonempty(phase) and set(contract) == PHASE_KEYS[study], "phase contract")
        if study == "III":
            fmt = contract["text"]["format"]
            require(set(contract["text"]) == {"format"} and fmt["type"] == "json_schema"
                    and fmt["strict"] is True and nonempty(fmt["name"])
                    and set(fmt) <= {"type", "strict", "schema", "name", "description"},
                    "strict structured output required")
            validate_schema(fmt["schema"])
        else:
            tools = contract["tools"]
            require(contract["parallel_tool_calls"] is False
                    and contract["tool_choice"] in ("auto", "required", "none")
                    and isinstance(tools, list) and tools, "VI phase needs local tools")
            seen = set()
            for tool in tools:
                require(set(tool) == {"type", "name", "description", "parameters", "strict"}
                        and tool["type"] == "function" and tool["strict"] is True
                        and nonempty(tool["description"]) and nonempty(tool["name"])
                        and tool["name"] not in seen, "invalid VI function")
                seen.add(tool["name"])
                validate_schema(tool["parameters"])


def assignment_id(series, row):
    return digest([series, {k: row[k] for k in IDENTITY}, row["body"]["model"]])


def envelope(dispatch, row):
    return dict(id=dispatch, study=row["study"], role=row["role"], body=row["body"],
                body_sha256=digest(row["body"]))


def validate(row, meta, dispatch):
    require(set(row) == FIELDS and row["study"] == meta["study"], "assignment fields")
    require(all(nonempty(row[k]) for k in ("project", "world", "branch"))
            and all(type(row[k]) is int and row[k] >= 0 for k in ("repeat", "step")),
            "invalid assignment key")
    lint.verify(envelope(dispatch, row))
    body = row["body"]
    contract = meta["contracts"][row["phase"]]
    require(set(body) <= {"model", "reasoning", "store", "truncation", "instructions",
                          "input", "service_tier"} | set(contract),
            "unsupported body parameter")
    require(canonical({k: body[k] for k in contract}) == canonical(contract),
            "contract drift")
    if "instructions" in body:
        require(nonempty(body["instructions"]), "invalid instructions")
    source = body["input"]
    if row["study"] == "VI":
        require(isinstance(source, list), "VI needs explicit history")
    if row["step"] == 0:
        if isinstance(source, list):
            require(all(isinstance(msg, dict) and set(msg) == {"role", "content"}
                        and msg["role"] == "user" and nonempty(msg["content"])
                        for msg in source), "initial input must contain only user text")
        else:
            require(nonempty(source), "empty input")
    else:
        require(row["study"] == "VI", "only VI has subsequent steps")


def advance(meta, row, result, phase, outputs):
    require(row["study"] == "VI" and result["status"] == "completed" and result["profile_match"]
            and result["format_valid"] and result["calls"], "no eligible calls")
    require(isinstance(outputs, list) and len(outputs) == len(result["calls"]),
            "one output per call")
    for item, call in zip(outputs, result["calls"]):
        require(set(item) == {"type", "call_id", "output"}
                and item["type"] == "function_call_output"
                and item["call_id"] == call["call_id"] and isinstance(item["output"], str),
                "output must match parent")
    body = row["body"]
    history = body["input"] + result["visible_history"] + outputs
    return dict(row, step=row["step"] + 1, phase=phase,
                body={**body, **meta["contracts"][phase], "input": history})


def calibration(study):
    if study == "III":
        schema = dict(type="object", required=["probe"], additionalProperties=False,
                      properties={"probe": {"type": "string", "enum": ["blue", "red", "abstain"]}})
        contracts = {"choice": {"text": {"format": dict(type="json_schema", name="probe",
                                                         strict=True, schema=schema)}}}
        phase = "choice"
        source = "Open calibration. Select the probe named blue."
    else:
        tool = dict(type="function", name="read_colour", description="Read the public example colour.",
                    parameters=dict(type="object", properties={}, required=[], additionalProperties=False),
                    strict=True)
        contracts = {p: dict(tools=[tool], tool_choice=choice, parallel_tool_calls=False)
                     for p, choice in (("read", "required"), ("answer", "none"))}
        phase = "read"
        source = [{"role": "user", "content": "Call read_colour, then reply with just the colour."}]
    assignments = []
    for role, model in MODELS.items():
        body = dict(model=model, reasoning={"effort": "xhigh"}, input=source, store=False,
                    truncation="disabled", service_tier="default", **contracts[phase])
        assignments.append(dict(study=study, project="open", world="colour", branch="calibration",
                                role=role, repeat=0, step=0, phase=phase, body=body))
    return dict(series=f"calibration-{study}-sol-v1", stage="calibration",
                builder="open-colour-v1", contracts=contracts, assignments=assignments)
