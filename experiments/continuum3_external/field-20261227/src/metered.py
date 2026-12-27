"""Two-turn API readers. Only explicit 'run --accept-usd 10' sends a pre-registered public packet."""
import argparse
from contextlib import contextmanager
import http.client
from pathlib import Path
import re
from time import perf_counter

from .files import CONFIG, MODEL, ROOT, canonical, dump, parse, read, sha, utc, write
from .readers import RAW, jobs, prompts

LIMIT = 10_000_000  # micro-USD
MAX_OUTPUT = {1: 768, 2: 4096}
LEDGER = ROOT / "raw" / "budget"
PRICE_URL = "https://developers.openai.com/api/docs/models/gpt-6.3-astra"


def usage_cost(usage):
    i, o = usage["input_tokens"], usage["output_tokens"]
    di = usage["input_tokens_details"]
    cached = di["cached_tokens"]
    written = di.get("cache_write_tokens")
    reasoning = usage["output_tokens_details"]["reasoning_tokens"]
    if (any(type(x) is not int or x < 0 for x in (i, o, cached, reasoning))
            or cached > i or reasoning > o or i > 272_000 or i + o != usage["total_tokens"]):
        raise ValueError("Invalid usage boundaries")
    upper = 20 * i + 40 * o
    price = None
    if written is not None:
        if type(written) is not int or not 0 <= written <= i - cached:
            raise ValueError("cache accounting")
        ttl = di.get("cache_write_tokens_details") or {}
        long_write = ttl.get("ttl_12h_tokens", 0 if not written else None)
        if long_write is not None:
            if not 0 <= long_write <= written:
                raise ValueError("write accounting")
            price = 8 * (i-cached-written) + .4 * cached + 10 * (written+long_write) + 40 * o
    return dict(conservative_usd_micro=upper, estimated_usd_micro=price)


def request(first, previous=None, second=None):
    conversation = [dict(role="user", content=first)]
    turn = 1
    if previous is not None:
        conversation.extend([dict(role="assistant", content=previous), dict(role="user", content=second)])
        turn = 2
    return dict(model=MODEL, input=conversation, reasoning={"effort": CONFIG["reasoning_effort"]},
                max_output_tokens=MAX_OUTPUT[turn], store=False, service_tier="default", tools=[])


def bound(body):
    # All UTF-8 bytes + 2048 tokens for the short, tool-free role envelope.
    count = len(canonical(body).encode()) + 2048
    if count > 100_000:
        raise ValueError("out of short-context design")
    return 20 * count + 40 * body["max_output_tokens"]


@contextmanager
def locked():
    LEDGER.mkdir(exist_ok=True, parents=True)
    guard = LEDGER / "WRITER.lock"
    with guard.open("x", encoding="ascii") as f:
        f.write(utc())
    try:
        yield
    finally:
        guard.unlink()


def reserved():
    total = 0
    for reservation in LEDGER.glob("*.reserve"):
        closed = reservation.with_suffix(".accounted")
        if closed.exists():
            total += read(closed)["conservative_usd_micro"]
        else:
            total += read(reservation)["ceiling"]
    return total


def authorize(sid, turn, body):
    ticket = LEDGER / f"{sid}-{turn}.reserve"
    if ticket.exists():
        raise ValueError(f"{sid} turn {turn} already attempted; no retry")
    ceiling = bound(body)
    spent = reserved()
    if spent + ceiling > LIMIT:
        raise ValueError("Blocked by hard USD ceiling")
    dump(ticket, dict(utc=utc(), ceiling=ceiling, before=spent, request_hash=sha(body)))
    return ticket


def post(body, key):
    # No redirect, SDK logging or transparent retry. Never serialize auth headers.
    start, sent = perf_counter(), utc()
    conn = http.client.HTTPSConnection("api.openai.com", timeout=420)
    stamp = dict(sent=sent)
    reply = ""
    try:
        conn.request("POST", "/v1/responses", canonical(body).encode(),
                     {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        response = conn.getresponse()
        raw = response.read()
        stamp.update(http=response.status, response_bytes=len(raw))
        if response.status == 200:
            obj = parse(raw)
            stamp.update(model=obj["model"], status=obj["status"], usage=obj["usage"],
                         effort=(obj.get("reasoning") or {}).get("effort"),
                         tier=obj.get("service_tier"), call_hash=sha(obj["id"]),
                         incomplete=(obj.get("incomplete_details") or {}).get("reason"))
            # Only observable text, no internal items or reasoning traces.
            reply = "".join(c["text"] for item in obj["output"] if item.get("type") == "message"
                            for c in item.get("content", []) if c.get("type") == "output_text")
        else:
            stamp.update(status="http_error")
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as exc:
        stamp.update(status="transport_or_format_error", error_type=type(exc).__name__)
    finally:
        conn.close()
    stamp.update(finished=utc(), latency_ms=(perf_counter()-start)*1000)
    return reply, stamp


def perform(job, turn, key):
    sid = job["session_id"]
    folder = RAW / sid
    receipt = folder / f"receipt-{turn}.json"
    start = perf_counter()
    first, plan = prompts(job)
    if (not job["api"] or job["track"] != "C" or job["first_hash"] != sha(first)
            or job["first_hash"] != sha(folder / "1.txt") or job["plan_hash"] != sha(plan)):
        raise ValueError(f"{sid}: not a registered C packet")
    if turn == 1:
        text, body = first, request(first)
    else:
        previous = (folder / "1.json").read_bytes()
        if sha(previous) != read(folder / "receipt-1.json")["reply_hash"]:
            raise ValueError("First reply changed")
        text, selection = prompts(job, previous, capture=not receipt.exists())
        write(folder / "2.txt", text)
        dump(folder / "selection.json", selection)
        body = request(first, previous.decode(), text)
    request_file = folder / f"api-{turn}.json"
    if receipt.exists():
        observed = read(receipt)
        if (sha(read(request_file)) != sha(body) or observed["request_hash"] != sha(body)
                or observed["reply_hash"] != sha(folder / f"{turn}.json")):
            raise ValueError("attempt changed")
        return observed
    write(request_file, canonical(body))
    prepared = (perf_counter()-start)*1000
    ticket = authorize(sid, turn, body)
    reply, observed = post(body, key)
    write(folder / f"{turn}.json", reply)
    observed.update(input_hash=sha(text), reply_hash=sha(reply), request_hash=sha(body),
                    reply_bytes=len(reply.encode()), request_bytes=request_file.stat().st_size,
                    input_bytes=len(text.encode()), prep_ms=prepared)
    dump(receipt, observed)
    if observed.get("usage"):
        price = usage_cost(observed["usage"])
        if price["conservative_usd_micro"] > bound(body):
            raise ValueError("Unexpected token envelope")
        dump(ticket.with_suffix(".accounted"), price)
    print(sid, turn, observed["status"], observed.get("usage"), "USD upper bound", reserved()/1e6,
          flush=True)
    return observed


def run(stage, turn, key):
    queue = jobs(stage)
    if turn == 2 and not all((RAW / j["session_id"] / "receipt-1.json").exists() for j in queue):
        raise ValueError("Withhold the target until every preview has been returned")
    for job in queue:
        event = perform(job, turn, key)
        if not event.get("usage") or event.get("effort") != "xhigh":
            raise ValueError("unmetered attempt or wrong effort")
        if not re.fullmatch(re.escape(MODEL)+r"(-\d{4}-\d\d-\d\d)?", event.get("model", "")):
            raise ValueError("wrong model")
        if event.get("tier") != "default":
            raise ValueError("unexpected tier")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("op", choices=["budget", "run"])
    parser.add_argument("--stage", choices=["instrument", "metered"])
    parser.add_argument("--turn", type=int, choices=[1, 2])
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--accept-usd", type=int, choices=[10])
    args = parser.parse_args()
    if args.op == "budget":
        return print({"reserved_upper_usd": reserved()/1e6})
    if not all((args.accept_usd, args.turn, args.stage, args.env_file)):
        parser.error("Live run requires stage, turn, env-file and accept-usd")
    token = re.search(r"(?m)^\s*OPENAI_API_KEY\s*=\s*([^\r\n]+)",
                      args.env_file.read_text("utf-8-sig"))
    if not token:
        parser.error("key not set")
    with locked():
        run(args.stage, args.turn, token.group(1).strip().strip("\"'"))


if __name__ == "__main__":
    main()
