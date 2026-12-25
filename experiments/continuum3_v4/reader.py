"""Единственный сетевой путь: отдельные Responses, без инструментов и повторов."""
from datetime import datetime, timezone
from hashlib import sha256
import json

from . import pilot, suite
from .design import LIMITS, MODEL
from .evidence import digest, require, save

ENDPOINT = "https://api.openai.com/v1/responses"


def _receipt(response):
    usage = response["usage"]
    parts = [part["text"] for item in response["output"] if item.get("type") == "message"
             for part in item["content"] if part["type"] == "output_text"]
    return dict(response_id=response["id"], model=response["model"], status=response["status"],
                effort=(response.get("reasoning") or {}).get("effort") or "unknown",
                output_text="".join(parts) if parts else None,
                input_tokens=usage["input_tokens"], output_tokens=usage["output_tokens"],
                cached_tokens=usage["input_tokens_details"]["cached_tokens"],
                reasoning_tokens=usage["output_tokens_details"]["reasoning_tokens"])


def _send_one(client, key, work, body, slot, seconds):
    request = json.loads(body)
    require(set(request) == {"input", "model", "reasoning", "store", "text", "max_output_tokens", "service_tier"}
            and request["service_tier"] == "default" and request["store"] is False and request["model"] == MODEL["model"]
            and request["reasoning"] == {"effort": MODEL["effort"]}
            and request["max_output_tokens"] == MODEL["max_output_tokens"], "invalid body")
    identity = sha256(body).hexdigest()
    trace = dict(slot=slot, body_sha256=identity, utc=datetime.now(timezone.utc).isoformat())
    dest = work / "receipts" / (identity + ".json")
    require(not dest.exists(), "prior receipt")
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key,
               "X-Client-Request-Id": slot}
    try:
        response = client.post(ENDPOINT, content=body, headers=headers, timeout=seconds)
    except Exception as exc:
        save(dest, dict(trace, transport_error=type(exc).__name__))
        raise
    trace.update(http_status=response.status_code, remote_sha256=sha256(response.content).hexdigest(),
                 request_id=response.headers.get("x-request-id"))
    if response.status_code in {401, 403, 429}:
        save(dest, trace)
        raise pilot.Rejected(response.status_code)
    if response.status_code != 200:
        save(dest, trace)
        raise ValueError("unconfirmed response")
    # Не сохраняем заголовки запроса, внутренние рассуждения, метаданные профиля или текст ошибок.
    obj = response.json()
    trace.update(response_id=obj.get("id"), status=obj.get("status"), model=obj.get("model"),
                 effort=(obj.get("reasoning") or {}).get("effort"), usage=obj.get("usage"),
                 tier=obj.get("service_tier"), created_at=obj.get("created_at"),
                 output=[c["text"] for m in obj.get("output", []) if m.get("type") == "message"
                         for c in m.get("content", []) if c.get("type") == "output_text"])
    save(dest, trace)
    return _receipt(obj)


def collect(root, vault, pin, plan_sha256, env_file):
    import httpx
    from dotenv import dotenv_values
    index, prereg = suite.load(root, vault)
    require(prereg["phase"] == "final" and pin == digest(prereg) and plan_sha256 == index["plan_sha256"],
            "only pinned final series")
    work = root / "pilot"
    report = pilot.audit(work, suite.panel(root, vault, index), plan_sha256)
    require(report["valid"] and report["assignments"] == 260 and report["slots"] <= LIMITS["requests"]
            and all(report["estimate"][k] <= n for k, n in LIMITS.items()), "unapproved plan")
    if report["status"]["state"] not in ("READY", "PARTIAL"):
        return report["status"]
    require(env_file and env_file.is_file() and env_file.name == ".env", "explicit .env required")
    key = dotenv_values(env_file, interpolate=False).get("OPENAI_API_KEY")
    require(key and key.isascii() and all(32 < ord(c) < 127 for c in key), "missing API key")
    with httpx.Client(transport=httpx.HTTPTransport(retries=0, trust_env=False),
                      trust_env=False, follow_redirects=False) as client:
        def send(body, slot, seconds):
            return _send_one(client, key, work, body, slot, seconds)
        return pilot.dispatch(work, plan_sha256, LIMITS, send)
