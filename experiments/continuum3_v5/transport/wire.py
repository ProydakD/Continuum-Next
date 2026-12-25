"""Одна физическая отправка или локальная фикстура. HTTP-заголовки не журналируются."""

import http.client
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from time import time

from jsonschema import Draft202012Validator

from .protocol import decode, matches_model, nonempty, require
from .pacing import HEADERS


def utc():
    return datetime.now(timezone.utc).isoformat()


def coordinator_sender():
    # Только live/resume, никогда не в импорте, аудите, разборе или пересчёте.
    import os
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    require(key and key.isascii() and all(32 < ord(c) < 127 for c in key),
            "OPENAI_API_KEY missing or unusable; no dispatch started")

    def send(payload, dispatch):
        client = http.client.HTTPSConnection("api.openai.com")
        try:
            client.request("POST", "/v1/responses", body=payload, headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + key,
                "X-Client-Request-Id": dispatch,
            })
            response = client.getresponse()
            headers = {k: response.getheader(k) for k in HEADERS if response.getheader(k)}
            return (response.status, response.read(), response.getheader("x-request-id"), headers)
        finally:
            client.close()

    return send


def tag(value):
    # Не писать текст ошибки сервера: в нём встречаются отражённые данные запроса.
    return value if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._:-]+", value) else None


def retry_at(header):
    if not header:
        return None
    try:
        if header.isdecimal():
            return time() + int(header)
        return parsedate_to_datetime(header).timestamp()
    except (ValueError, TypeError, OverflowError):
        return None


def failure(reason):
    return dict(transport="unknown", status=None, reason=reason, response_id=None,
                model=None, text=None, calls=[], parsed=None, format_valid=False,
                usage=None, http=None, request_id=None, retry_at=None,
                visible_history=[], rate_limits={}, profile_match=False)


def parse_output(receipt, row, output):
    fragments = []
    calls = receipt["calls"]
    refusal = False
    for part in output:
        if part["type"] == "reasoning":
            continue
        if part["type"] == "function_call":
            calls.append({k: part[k] for k in ("type", "call_id", "name", "arguments")})
            receipt["visible_history"].append(calls[-1])
            continue
        require(part["type"] == "message" and part["role"] == "assistant", "output type")
        for item in part["content"]:
            if item["type"] == "refusal":
                refusal = True
            else:
                require(item["type"] == "output_text", "content type")
                fragments.append(item["text"])
                if row["study"] == "VI":
                    receipt["visible_history"].append(dict(role="assistant", content=item["text"]))
    receipt["text"] = "".join(fragments)
    if refusal:
        receipt["reason"] = "refusal"
    if refusal or receipt["status"] != "completed":
        return
    body = row["body"]
    if row["study"] == "III":
        require(not calls, "unexpected tool")
        parsed = decode(receipt["text"])
        require(Draft202012Validator(body["text"]["format"]["schema"]).is_valid(parsed),
                "bad structured response")
        receipt["parsed"] = parsed
    elif calls:
        tools = {t["name"]: t["parameters"] for t in body["tools"]}
        require(body["tool_choice"] != "none" and len(calls) == 1, "unexpected calls")
        for call in calls:
            require(nonempty(call["call_id"]) and isinstance(call["arguments"], str)
                    and call["name"] in tools and Draft202012Validator(
                        tools[call["name"]]).is_valid(decode(call["arguments"])), "bad arguments")
    else:
        require(body["tool_choice"] != "required" and nonempty(receipt["text"]), "empty final")
    receipt["format_valid"] = True


def project(row, http, raw, request_id, headers):
    receipt = failure("invalid_response")
    rates = {k: headers[k] for k in HEADERS if k in headers and isinstance(headers[k], str)}
    receipt.update(http=http, request_id=tag(request_id), retry_at=retry_at(rates.get("retry-after")),
                   rate_limits=rates)
    try:
        doc = decode(raw)
        error = doc.get("error") or {}
        code = tag(error.get("code")) or tag(error.get("type"))
        if http != 200:
            rejected = http in (400, 401, 403, 404, 422, 429) and bool(error)
            receipt.update(transport="rejected" if rejected else "unknown",
                           reason=code or f"http_{http}", param=tag(error.get("param")))
            return receipt
        require(tag(doc["id"]) and tag(doc["model"]) and tag(doc["status"]),
                "missing response identity")
        reason = code or tag((doc.get("incomplete_details") or {}).get("reason"))
        usage = doc.get("usage")
        receipt.update(transport="received", status=tag(doc["status"]), reason=reason,
                       response_id=tag(doc["id"]), model=tag(doc["model"]),
                       created_at=doc.get("created_at"), service_tier=tag(doc.get("service_tier")),
                       effort=tag((doc.get("reasoning") or {}).get("effort")),
                       usage=usage if isinstance(usage, dict) else None)
        receipt["profile_match"] = (matches_model(row["body"]["model"], doc["model"])
                                    and receipt["effort"] in (None, "xhigh"))
        if not receipt["profile_match"]:
            receipt["reason"] = receipt["reason"] or "profile_mismatch"
        parse_output(receipt, row, doc.get("output") or [])
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        receipt["reason"] = receipt["reason"] or "invalid_format"
    return receipt


def exchange(sender, payload, dispatch, row):
    try:
        return project(row, *sender(payload, dispatch))
    except (OSError, http.client.HTTPException, UnicodeError) as exc:
        # После sending даже потеря ответа — не доказательство отсутствия списания.
        return failure(type(exc).__name__)
