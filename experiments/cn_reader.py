"""Изолированный читатель платного синтетического пилота. По умолчанию — только оценка."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import time

from continuum_next.ledger import canonical, unique_fields
from continuum_next.privacy import contains_secret

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "artifacts/cn-next-01/plan.json"
PIN = "3f9e9291e57735114f76e168e2321a1a2152018440e90a1902a2bc066856f5bd"
ENDPOINT = "https://api.openai.com/v1/responses"
MODEL = "gpt-6-luna"
EFFORT = "low"
PRICES = {"input": 0.1, "output": 0.5, "cached": 0.01, "write": 0.125}
CALL_LIMIT = 56  # восемь дополнительных локальных вызовов encoder учтены отдельно
MAX_INPUT = 8192
MAX_OUTPUT = 2048
MAX_USD = (MAX_INPUT * 0.25 + MAX_OUTPUT * PRICES["output"]) / 1e6


def _hash(value):
    return sha256(canonical(value).encode()).hexdigest()


def metadata() -> dict:
    return {"schema": "cn.reader/1", "model": MODEL, "effort": EFFORT,
            "source": sha256(Path(__file__).read_bytes()).hexdigest(), "plan_sha256": PIN,
            "endpoint": ENDPOINT, "prices": PRICES, "units": "USD per 1M tokens; standard, short",
            "price_source": "https://developers.openai.com/api/docs/pricing", "accessed": "2026-12-24",
            "max_usd_each": MAX_USD, "max_calls": CALL_LIMIT, "max_input": MAX_INPUT, "max_output": MAX_OUTPUT,
            "max_usd": MAX_USD * CALL_LIMIT, "max_tokens": (MAX_INPUT + MAX_OUTPUT) * CALL_LIMIT,
            "max_seconds": 7200, "max_bytes": 1 << 30, "parallelism": 1, "automatic_retries": 0,
            "store": False, "cache": "explicit without breakpoints", "scope": "synthetic only"}


def _save(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        out.write(canonical(value) + "\n")
        out.flush()
        os.fsync(out.fileno())


def _load(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique_fields)


def init(root):
    if sha256(PLAN.read_bytes()).hexdigest() != PIN:
        raise ValueError("pilot plan drift")
    root.mkdir(exist_ok=False, parents=True)
    _save(root / "config.json", metadata())


def audit(root: Path) -> dict:
    config = _load(root / "config.json")
    if metadata() != config or sha256(PLAN.read_bytes()).hexdigest() != PIN:
        raise ValueError("reader, method or tariff changed; do not resume")
    requests = sorted(root.glob("request-*.json"))
    received = set(root.glob("result-*.json"))
    if len(requests) > CALL_LIMIT:
        raise ValueError("call limit exceeded")
    seconds = []
    usage = []
    pending = []
    assignments = set()
    for path in requests:
        request = _load(path)
        key = _hash(request["assignment"])
        if (key in assignments or path.name != f"request-{key}.json" or request["config"] != _hash(config)):
            raise ValueError("incompatible reservation")
        assignments.add(key)
        seconds.append(request["at"])
        answer = root / f"result-{key}.json"
        if answer not in received:
            pending.append(key)
            continue
        received.remove(answer)
        item = _load(answer)
        if item["request"] != _hash(request) or item["checksum"] != _hash(item["response"]):
            raise ValueError("receipt mismatch")
        if item["response"].get("usd") is None:
            pending.append(key)
        else:
            usage.append(item["response"])
    if received:
        raise ValueError("receipt without reservation")
    return dict(calls=len(requests), remaining=CALL_LIMIT - len(requests), unresolved=pending,
                failed=sum(row["status"] != "ok" for row in usage),
                first=min(seconds) if seconds else None, known={k: sum(row[k] for row in usage)
                for k in ("tokens_in", "tokens_out", "wait_ms", "usd")})


def _decode(result: dict) -> dict:
    usage = result["usage"]
    inp, out = usage["input_tokens"], usage["output_tokens"]
    details = usage.get("input_tokens_details", {})
    cached = details.get("cached_tokens", 0)
    written = details.get("cache_write_tokens", 0)
    if not all(type(v) is int and v >= 0 for v in (inp, out, cached, written)) or cached + written > inp:
        raise ValueError("unrecognized usage")
    usd = ((inp - cached - written) * PRICES["input"] + cached * PRICES["cached"]
           + written * PRICES["write"] + out * PRICES["output"]) / 1e6
    text = "".join(part["text"] for item in result.get("output", []) if item.get("type") == "message"
                   for part in item["content"] if part["type"] == "output_text")
    model = result.get("model", "")
    effort = (result.get("reasoning") or {}).get("effort")
    ok = result.get("status") == "completed" and text and not contains_secret(text)
    if (model != MODEL and not model.startswith(MODEL + "-")) or effort not in (EFFORT, None):
        raise ValueError("model configuration mismatch")
    if inp > MAX_INPUT or out > MAX_OUTPUT or result.get("service_tier") not in (None, "default", "standard"):
        raise ValueError("service limits changed; reconcile")
    return dict(text=text if ok else "", tokens_in=inp, tokens_out=out, usd=usd, cached=cached,
                cache_write=written, status="ok" if ok else "error", reason="completed" if ok else "no_valid_text",
                reported_model=model, reported_effort=effort, response_sha256=_hash(result))


def _send(payload, token):
    import httpx

    # Не записываем URL из окружения, заголовки, ошибки с телом ответа или приватные данные.
    try:
        rsp = httpx.post(ENDPOINT, json=payload, headers={"Authorization": "Bearer " + token},
                         follow_redirects=False, trust_env=False, timeout=90)
        if rsp.status_code == 200:
            return _decode(rsp.json())
        status, reason = "error", "http_" + str(rsp.status_code)
    except httpx.TimeoutException:
        status, reason = "timeout", "check_billing"
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        status, reason = "error", "unverified_response_or_usage"
    return dict(text="", tokens_in=None, tokens_out=None, usd=None, status=status, reason=reason)


def read(prompt: str, assignment: str) -> dict:
    """Резервирование строго до POST. Неопределённый ответ останавливает всю серию."""
    from dotenv import dotenv_values

    root = Path(os.environ["CN_READER_RUN"]).resolve(strict=True)
    if (not isinstance(assignment, str) or not assignment or len(assignment) > 250 or not prompt
            or len(prompt.encode()) > 7100 or contains_secret(prompt) or contains_secret(assignment)):
        raise ValueError("unsupported pilot input")
    payload = dict(model=MODEL, input=prompt, reasoning={"effort": EFFORT}, store=False,
                   service_tier="default", max_output_tokens=MAX_OUTPUT, prompt_cache_options={"mode": "explicit"})
    key = _hash(assignment)
    request_file = root / f"request-{key}.json"
    receipt = root / f"result-{key}.json"
    lock = root / "writer.lock"
    with lock.open("x") as handle:
        handle.write(str(os.getpid()))
    try:
        totals = audit(root)
        if totals["unresolved"]:
            raise RuntimeError("unresolved request; reconcile billing without resubmitting")
        if request_file.exists():
            if _load(request_file)["payload"] != _hash(payload):
                raise ValueError("assignment already bound to another request")
            return _load(receipt)["response"]
        now = time.time()
        if (not totals["remaining"] or now - (totals["first"] or now) > 7100
                or sum(p.stat().st_size for p in root.iterdir()) + (1 << 20) > 1 << 30):
            raise RuntimeError("pilot limit reached")
        token = dotenv_values(ROOT / ".env", interpolate=False).get("OPENAI_API_KEY")
        if not token:
            raise RuntimeError("missing pilot credential")
        request = dict(assignment=assignment, payload=_hash(payload), at=now, config=_hash(metadata()))
        _save(request_file, request)
        start = time.monotonic()
        result = _send(payload, token)
        result["wait_ms"] = round((time.monotonic() - start) * 1000, 3)
        _save(receipt, dict(request=_hash(request), response=result, checksum=_hash(result)))
        return result
    finally:
        lock.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--init", type=Path)
    group.add_argument("--audit", type=Path)
    args = parser.parse_args()
    if args.init:
        init(args.init)
    print(json.dumps(audit(args.audit) if args.audit else metadata(), indent=2))


if __name__ == "__main__":
    main()

