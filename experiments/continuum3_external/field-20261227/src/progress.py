"""Read-only inventory of first attempts; use for an interruption or missing usage."""
import argparse
from pathlib import Path

from .files import dump, jsonl
from .metered import LEDGER, reserved
from .observations import read_c, session_row
from .readers import RAW, SPECS, jobs, session_plan


def status(job):
    sid = job["session_id"]
    path = RAW / sid
    for t in (1, 2):
        receipt = path / f"receipt-{t}.json"
        submitted = path / f"{t}.json"
        if not receipt.exists():
            if (LEDGER / f"{sid}-{t}.reserve").exists() or submitted.exists():
                return f"unresolved_{t}_do_not_resubmit"
            return f"pending_{t}"
    try:
        session_row(job)
    except (ValueError, KeyError, TypeError, OSError):
        return "invalid_receipt_do_not_resubmit"
    return "recorded"


def inventory():
    return [dict(j, status=status(j)) for name in SPECS if session_plan(name).exists() for j in jobs(name)]


def partial_c(out):
    """Report only after keys are released. No guesses for missing usage or missing assignments."""
    if out.exists():
        raise FileExistsError(out)
    overview, observations = [], []
    for job in jobs("metered"):
        state = status(job)
        overview.append(dict(job, status=state))
        if state == "recorded":
            observations.extend(read_c(job, session_row(job)))
    if all(r["status"] == "recorded" for r in overview):
        raise ValueError("use the full replay")
    by_key = {}
    for item in observations:
        key = (item["family"], item["event"], item["repeat"])
        by_key.setdefault(key, {})[item["arm"]] = item["metrics"]["success"]
    pairs = [dict(family=f, event=e, repeat=r, candidate=d["combined"], control=d["target"])
             for (f, e, r), d in sorted(by_key.items()) if {"combined", "target"} <= d.keys()]
    jsonl(out / "attempts.jsonl", overview)
    jsonl(out / "available.jsonl", observations)
    jsonl(out / "descriptive-pairs-only.jsonl", pairs)
    dump(out / "decision.json", dict(track="C", decision="blocked", reason="incomplete_reader_run",
                                      reserved_usd=reserved()/1e6, available_primary_pairs=len(pairs),
                                      missing_imputed=False, macro=None))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--partial-c", type=Path)
    opts = cli.parse_args()
    if opts.partial_c:
        partial_c(opts.partial_c)
    else:
        entries = inventory()
        for row in entries:
            if row["status"] != "recorded":
                print(row["session_id"], row["stage"], row["status"])
        print("Recorded", sum(row["status"] == "recorded" for row in entries), "/", len(entries))
        print("Reserved (USD)", reserved()/1e6)
