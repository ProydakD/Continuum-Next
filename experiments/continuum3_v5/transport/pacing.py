"""Паузы и параллельность задают фактические ответы сервиса, не бюджет T5."""

import math
import re

HEADERS = ("x-ratelimit-remaining-requests", "x-ratelimit-remaining-tokens",
           "x-ratelimit-limit-requests", "x-ratelimit-limit-tokens",
           "x-ratelimit-reset-requests", "x-ratelimit-reset-tokens", "retry-after")
DURATION = re.compile(r"(\d+(?:\.\d+)?)(ms|s|m|h|d)")
SECONDS = {"ms": .001, "s": 1, "m": 60, "h": 3600, "d": 86400}


def delay(value):
    if not value:
        return None
    pieces = DURATION.findall(value)
    if not pieces or "".join(count + unit for count, unit in pieces) != value:
        return None
    wait = sum(float(count) * SECONDS[unit] for count, unit in pieces)
    return wait if math.isfinite(wait) else None


def update(previous, receipt, dispatch, now):
    """После подтверждённого 429 с инструкцией провайдера создаём новую попытку."""
    gate = dict(previous)
    gate.update(headers=receipt["rate_limits"], observed=now)
    total = (receipt.get("usage") or {}).get("total_tokens")
    if type(total) is int and total > 0:
        gate["last_tokens"] = total
    until = receipt.get("retry_at")
    gate["resume_at"] = max(gate.get("resume_at", 0), until or 0)
    status = receipt["http"]
    limited = (status == 429 and receipt["transport"] == "rejected"
               and receipt["reason"] == "rate_limit_exceeded")
    if limited and not until:
        reset = max(delay(gate["headers"].get("x-ratelimit-reset-" + resource)) or 0
                    for resource in ("requests", "tokens"))
        if reset:
            until = now + reset
            gate["resume_at"] = max(gate["resume_at"], until)
    if limited and until and until > now:
        return gate, True
    if status in (401, 403, 404, 429) and receipt["transport"] == "rejected":
        category = {401: "auth", 403: "permission", 404: "unavailable", 429: "rate_or_quota"}
        if receipt["reason"] == "insufficient_quota":
            category[429] = "quota"
        elif limited:
            category[429] = "rate_without_retry_time"
        gate["blocked_by"] = dispatch
        gate["category"] = category[status]
    return gate, False


def eligibility(gate, inflight, now):
    """(Можно отправить сейчас, ближайшее время повторной проверки).

    Стартуем по одной пробе на читателя. Параллельные передачи используют остаток
    запросов и последнее измерение токенов как прогноз, не обрезая вход или ответ.
    """
    if gate.get("blocked_by"):
        return False, None
    if gate.get("resume_at", 0) > now:
        return False, gate["resume_at"]
    if not gate:
        return not inflight, None
    headers = gate["headers"]
    wake = 0
    for resource in ("requests", "tokens"):
        left = headers.get("x-ratelimit-remaining-" + resource)
        if not left or not left.isdecimal():
            continue
        duration = delay(headers.get("x-ratelimit-reset-" + resource))
        if duration is None or now >= gate["observed"] + duration:
            continue
        demand = 1 if resource == "requests" else gate.get("last_tokens", 1)
        if int(left) < (inflight + 1) * demand:
            wake = max(wake, gate["observed"] + duration)
    if wake:
        return False, wake
    return True, None
