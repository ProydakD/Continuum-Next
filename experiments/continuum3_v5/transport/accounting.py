"""Отдельный пересчёт по наблюдаемому usage, не ограничитель очереди."""

from collections import Counter
from decimal import Decimal
from pathlib import Path
from .protocol import decode, digest, matches_model, require

DEFAULT_RATES = decode(Path(__file__).with_name("standard-2026-12-25.json").read_bytes())


def usd(value):
    return format(value / 1_000_000, "f")


def tokens(n):
    return type(n) is int and n >= 0


def price(result, requested, date, rates=DEFAULT_RATES):
    quote = {"rate_sha256": digest(rates), "date": date, "reason": None,
             "usd": None, "min_usd": None, "max_usd": None}

    def unavailable(reason):
        return dict(quote, reason=reason)

    if not result or result["transport"] != "received":
        return unavailable("unconfirmed_charge")
    if result["service_tier"] != rates["tier"] or rates["tier"] != "default":
        return unavailable("unknown_tier")
    if rates["verified_utc"] != date:
        return unavailable("unverified_date")
    if requested not in rates["models"] or not matches_model(requested, result["model"]):
        return unavailable("unknown_model")
    usage = result.get("usage") or {}
    n, out = usage.get("input_tokens"), usage.get("output_tokens")
    if not tokens(n) or not tokens(out):
        return unavailable("usage_missing")
    details = usage.get("input_tokens_details")
    if not isinstance(details, dict):
        details = {}
    read, write = details.get("cached_tokens"), details.get("cache_write_tokens")
    if ((read is not None and not tokens(read)) or (write is not None and not tokens(write))
            or (read or 0) + (write or 0) > n
            or usage.get("total_tokens", n + out) != n + out):
        return unavailable("inconsistent_usage")
    long = n > rates["ordinary_context_through"]
    quote["context"] = "long" if long else "ordinary"
    r = {k: Decimal(str(v)) for k, v in rates["models"][requested].items()}
    in_factor = Decimal(rates["long_input_multiplier"]) if long else Decimal(1)
    out_factor = Decimal(rates["long_output_multiplier"]) if long else Decimal(1)
    # Выход уже включает затраты на reasoning. Из n вычитаем чтение и запись.
    known = out * r["output"] * out_factor + (read or 0) * r["cached"] * in_factor
    remainder = n - (read or 0) - (write or 0)
    possible = [r["input"]]
    uncertain = []
    if read is None and remainder:
        possible.append(r["cached"])
        uncertain.append("cached_tokens")
    if write is None and remainder:
        possible.extend([r["write_30m"], r["write_12h"]])
        uncertain.append("cache_write_tokens")
    unknown_write = write or 0
    split = details.get("cache_write_tokens_details")
    if isinstance(split, dict):
        half_hour, half_day = split.get("ttl_30m_tokens"), split.get("ttl_12h_tokens")
        if tokens(half_hour) and tokens(half_day) and write is not None:
            if half_hour + half_day != write:
                return unavailable("inconsistent_cache_write")
            known += (half_hour * r["write_30m"] + half_day * r["write_12h"]) * in_factor
            unknown_write = 0
    if unknown_write:
        uncertain.append("write_retention")
    low = known + (remainder * min(possible) + unknown_write * r["write_30m"]) * in_factor
    high = known + (remainder * max(possible) + unknown_write * r["write_12h"]) * in_factor
    return dict(quote, min_usd=usd(low), max_usd=usd(high),
                usd=usd(low) if low == high else None, reason="+".join(uncertain) or None)


def recount(queue, rates=None):
    if rates is None:
        rates = DEFAULT_RATES
    require(rates["unit"] == "USD per 1000000 tokens", "unexpected rate unit")
    meta = queue.metadata()
    rows = {}
    response_ids = set()
    for record in queue.receipts():
        result = record["result"]
        model = record["requested_model"]
        actual = result.get("model") if result else None
        key = (record["role"], model, actual)
        if key not in rows:
            rows[key] = dict(role=key[0], requested_model=model, returned_model=actual,
                             assignments=set(), body_hashes=set(), attempts=0,
                             prepared=0, sending=0, terminal=0, first_dispatches=0,
                             retransmissions=0, received=0, unique_receipts=0,
                             model_completed=0, format_valid=0, duplicate_receipts=0,
                             usage_records=0, tokens=Counter(), missing_tokens=Counter(),
                             exact_usd=Decimal(0), min_usd=Decimal(0), max_usd=Decimal(0),
                             price_unknown=Counter(), lower_bound_only=False)
        row = rows[key]
        row["attempts"] += 1
        row["assignments"].add(record["assignment_id"])
        row["body_hashes"].add(record["body_sha256"])
        row[record["state"]] += 1
        if not record["sent"]:
            continue
        row["first_dispatches" if record["attempt"] == 1 else "retransmissions"] += 1
        quote = price(result, model, record["sent"][:10], rates)
        if result and result["transport"] in ("received", "duplicate"):
            row["received"] += 1
            if (not result["response_id"] or result["response_id"] in response_ids
                    or result["transport"] == "duplicate"):
                row["duplicate_receipts"] += 1
                row["price_unknown"]["nonunique_receipt"] += 1
                row["lower_bound_only"] = True
                continue
            response_ids.add(result["response_id"])
            row["unique_receipts"] += 1
            row["model_completed"] += result["status"] == "completed"
            row["format_valid"] += result["format_valid"]
            usage = result.get("usage") or {}
            row["usage_records"] += bool(usage)
            counts = {name: usage.get(name) for name in ("input_tokens", "output_tokens")}
            for key, name in (("input", "cache_write_tokens"), ("input", "cached_tokens"),
                              ("output", "reasoning_tokens")):
                details = usage.get(key + "_tokens_details")
                counts[name] = details.get(name) if isinstance(details, dict) else None
            if tokens(counts["output_tokens"]) and tokens(counts["reasoning_tokens"]):
                counts["nonreasoning_output_tokens"] = counts["output_tokens"] - counts["reasoning_tokens"]
            else:
                counts["nonreasoning_output_tokens"] = None
            for name, count in counts.items():
                if tokens(count):
                    row["tokens"][name] += count
                else:
                    row["missing_tokens"][name] += 1
        if quote["usd"] is not None:
            row["exact_usd"] += Decimal(quote["usd"])
        else:
            row["price_unknown"][quote["reason"]] += 1
        if quote["max_usd"] is None:
            row["lower_bound_only"] = True
        else:
            for field in ("min_usd", "max_usd"):
                row[field] += Decimal(quote[field])
    for row in rows.values():
        for field in ("assignments", "body_hashes"):
            row[field] = len(row[field])
        for field in ("exact_usd", "min_usd", "max_usd"):
            row[field] = format(row[field], "f")
        if row["lower_bound_only"]:
            row["max_usd"] = None
        row["total_usd"] = None if row["price_unknown"] else row["exact_usd"]
    initial = meta.get("n_initial", len(meta.get("initial", [])))
    return dict(series=meta["series"], stage=meta["stage"], initial=initial,
                plan_sha256=meta["plan_sha256"], rate_sha256=digest(rates),
                unique_receipts=len(response_ids), groups=list(rows.values()))


def estimate(scenarios, rates=DEFAULT_RATES):
    """Внешние сценарии не модифицируют планы, очередь или параметры модели."""
    for scenario in scenarios:
        require(set(scenario) == {"label", "model", "dispatches", "usage"}
                and tokens(scenario["dispatches"]), "invalid estimate")
        model = scenario["model"]
        assumed = dict(model=model, service_tier=rates["tier"], usage=scenario["usage"],
                       transport="received")
        quote = price(assumed, model, rates["verified_utc"], rates)
        for field in ("min_usd", "max_usd", "usd"):
            if quote[field] is not None:
                quote[field] = format(Decimal(quote[field]) * scenario["dispatches"], "f")
        yield dict(scenario, estimate=quote)
