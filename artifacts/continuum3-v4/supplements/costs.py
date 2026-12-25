"""Раздельный учёт локальных затрат, цены ответов и времени инженерной сессии."""
from decimal import Decimal
from pathlib import Path
import json
import sys


def read(path):
    return json.loads(path.read_bytes())


def check(test, why):
    if not test:
        raise ValueError(why)


def report(folder, root):
    tables = folder / "tables"
    runs = read(tables / "resources.json")
    ledger = read(folder / "logs/receipts-audit.stdout")
    score = read(root.parent / "audit/pilot.json")
    calls = read(folder / "supplements/II/diagnostics.json")
    check(Decimal(calls["usd"]) == Decimal(ledger["total_usd"]), "inconsistent API cost")
    check(score["status"]["received"] == ledger["known_receipts"] == calls["physical_calls"],
          "incorrect request count")
    quantities = {}
    for d, group in runs.items():
        usage = [read(f) for f in (root / "trials" / d).glob("*/usage.json")]
        check(len(usage) == group["n"], "project count differs")
        for key in ("bytes", "cpu_ns", "wall_ns", "requests"):
            check(sum(r[key] for r in usage) == group[key], d + " usage: " + key)
        totals = {k: v for k, v in group.items() if k != "branch_medians"}
        quantities[d] = totals
    iv = read(tables / "IV/adaptation-summary.json")["branches"]
    v = read(tables / "V/transfer.json")["branches"]
    stores = {"FULL", "DONOR", "EMPTY", "INDEX", "RULES", "NO_CACHE", "NOISY",
              "WITHOUT_1", "WITHOUT_2", "WITHOUT_3"}
    i = read(tables / "synthesis.json")
    iii = read(tables / "III/aggregate.json")["costs"]
    synthetic = {
        "I": dict(primary=sum(row["cost"] for row in i["totals"].values()),
                  perturbations=sum(row["cost"] for row in i["diagnostics"].values()),
                  fresh_recoveries=i["recovery"]),
        "III": dict(own=iii["own"], prefix_once=iii["shared"], snapshots=iii["fresh"], transfers=iii["starts"]),
        "IV": dict(probes=sum(row["probe_cost"] for row in iv.values()),
                   reconciliations=sum(row["audit_cost"] for row in iv.values())),
        "V": dict(probes=sum(row["cost"] - row["history_cost"] for row in v.values()),
                  source_holders=sum(v[b]["history_cost"] for b in stores)),
    }
    primary = {d: sum(events.values()) for d, events in synthetic.items()}
    secondary = sum(v[b]["history_cost"] for b in v if b not in stores)
    command_names = ["final-prepare", "final-run", "final-live", "final-recount", "final-report",
                     "deterministic-recount", "clean-runtime", "clean-all", "clean-tests"]
    commands = {k: read(folder / "logs" / (k + ".json"))["duration"] for k in command_names}
    roles = read(folder / "agents.json")
    return dict(local=quantities, local_workers_sum={
                    k: sum(r[k] for r in runs.values()) for k in ("bytes", "wall_ns", "cpu_ns", "requests")},
                synthetic_components=synthetic, synthetic=primary, synthetic_total=sum(primary.values()),
                synthetic_repurchased_views_V=secondary,
                pilot_evaluation_probe_units=sum(r["cost"] for r in score["rows"]),
                pilot_status=ledger["status"], pilot_tokens_and_attempts=ledger["usage"],
                pilot_usd_tariff=ledger["total_usd"], invoice_usd=ledger["invoice_usd"],
                command_seconds_nonadditive=commands,
                developer=dict(roles=len(roles), continuations=sum(len(r.get("continuations", [])) for r in roles),
                               first_delegation_utc=min(r["issued_utc"] for r in roles), tokens=None, usd=None))


if __name__ == "__main__":
    print(json.dumps(report(Path(sys.argv[1]), Path(sys.argv[2])), ensure_ascii=False, sort_keys=True, indent=2))
