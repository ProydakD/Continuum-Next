"""Безопасная граница callback. Никаких заголовков, ID ответа, тел ошибок или произвольного текста."""
from __future__ import annotations

import json
import re

from ..codec import require, wire
from .cases import INPUT, MODEL, OUTPUT
from .reading import simulate

ERRORS = {
    "invalid_request_error", "invalid_api_key", "authentication_error", "invalid_value",
    "permission_denied", "permission_error", "insufficient_permissions", "insufficient_scope",
    "model_not_found", "unsupported_parameter", "unsupported_value", "invalid_json_schema",
    "invalid_prompt", "rate_limit_error", "rate_limit_exceeded", "insufficient_quota", "server_error",
    "invalid_type", "missing_required_parameter", "context_length_exceeded", "unknown_parameter",
}
KEYS = {"action", "ids", "args", "quantity", "price", "bindings", "project", "source", "version",
        "environment", "basis", "next_source", "values"}


def _synthetic(x):
    if type(x) is dict:
        return x.keys() <= KEYS and all(_synthetic(v) for v in x.values())
    if type(x) is list:
        return all(_synthetic(v) for v in x)
    if type(x) is str:
        return bool(re.fullmatch(r"[a-zA-Z0-9_ .-]{0,20}", x)) and not x.lower().startswith("sk-")
    return x is None or type(x) in (bool, float, int)


def _unique(items):
    require(len(items) == len(dict(items)), "duplicate JSON key")
    return dict(items)


def _proposal(reply):
    output = reply.get("output")
    if type(output) is not list:
        return "missing_output", None
    messages = [m for m in output if type(m) is dict and m.get("type") == "message"]
    content = messages[0].get("content") if len(messages) == 1 else None
    if type(content) is not list or len(content) != 1 or type(content[0]) is not dict:
        return "invalid_output", None
    part = content[0]
    if part.get("type") == "refusal":
        return "model_refusal", None
    if part.get("type") != "output_text" or type(part.get("text")) is not str:
        return "invalid_output", None
    try:
        answer = json.loads(part["text"], object_pairs_hook=_unique)
        if type(answer) is dict and len(wire(answer).encode()) <= 8192 and _synthetic(answer):
            return "proposal", answer
    except (ValueError, RecursionError):
        return "invalid_json", None
    return "unsafe_output", None


def _obj(value):
    return value if type(value) is dict else {}


def _number(value):
    return value if type(value) is int and value >= 0 else None


def _category(value):
    if value is None:
        return None
    return value if type(value) is str and value in ERRORS else "other"


def _known_model(name):
    return type(name) is str and re.fullmatch(re.escape(MODEL) + r"(-[0-9]{4}-[0-9]{2}-[0-9]{2})?", name)


def _normalize(reply):
    reply = _obj(reply)
    usage, error = _obj(reply.get("usage")), _obj(reply.get("error"))
    details = _obj(usage.get("input_tokens_details"))
    model = reply.get("model")
    cached = _number(details.get("cached_tokens"))
    if "cached_tokens" in details and cached is None:
        cached = -1
    status = reply.get("status")
    kind, answer = _proposal(reply)
    known = ("completed", "incomplete", "failed", "timeout", "transport_error")
    return dict(http_status=_number(reply.get("http_status", 200 if "output" in reply else None)),
                code=_category(error.get("code")), type=_category(error.get("type")),
                status=status if status in known else "unknown", model=model if _known_model(model) else None,
                tier_ok=reply.get("service_tier", "default") == "default",
                input_tokens=_number(usage.get("input_tokens")), output_tokens=_number(usage.get("output_tokens")),
                cached_tokens=cached, kind=kind, proposal=answer)


def measure(body, transport):
    if transport is None:
        return dict(model="program", input_tokens=0, output_tokens=0, cached_tokens=None,
                    kind="proposal", proposal=simulate(body))
    snapshot = json.loads(wire(body))
    try:
        reply = transport(snapshot)
    except TimeoutError:
        reply = {"status": "timeout", "http_status": None}
    except Exception:
        # Ошибка callback может содержать URL, заголовок или ключ. Повтор запрещён.
        reply = {"status": "transport_error", "http_status": None}
    return dict(_normalize(reply), unchanged=wire(snapshot) == wire(body))


def issue(result, mode, version, body):
    if mode == "simulation":
        require(wire(result) == wire(measure(body, None)), "simulation drift")
        return None
    if not result["unchanged"]:
        return "input_mutated"
    if result["status"] in ("timeout", "transport_error"):
        return result["status"]
    if result["http_status"] != 200 or result["code"] or result["type"]:
        return "http_error"
    if result["status"] != "completed":
        return "not_completed"
    if not _known_model(result["model"]) or (version is not None and version != result["model"]):
        return "model_drift"
    if not result["tier_ok"]:
        return "tier_drift"
    if result["kind"] != "proposal":
        return result["kind"]
    proposal = result["proposal"]
    require(type(proposal) is dict and _synthetic(proposal) and len(wire(proposal).encode()) <= 8192,
            "unsafe proposal")
    inputs, outputs, cached = result["input_tokens"], result["output_tokens"], result["cached_tokens"]
    if (type(inputs) is not int or not 0 < inputs <= INPUT or type(outputs) is not int or not 0 < outputs <= OUTPUT
            or (cached is not None and (type(cached) is not int or not 0 <= cached <= inputs))):
        return "missing_or_excess_usage"
    return None
