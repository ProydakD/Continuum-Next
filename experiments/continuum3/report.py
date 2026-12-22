"""Сверка расходов и состава сохранённых пакетов. Не меняет оценщик протокола."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path

from .protocol import ARMS, digest
from .runner import execute, load
from .scores import binding


def check_forecasts(steps, counts):
    # Диагностика по тому, что автор уже видел. Ни эталон, ни допуск не изменяются.
    for step in steps:
        if step["role"] != "publish" or step["skip"]:
            continue
        proposed = step["answer"]
        payload = json.loads(step["request"]["input"])
        lab = payload["lab"]

        def predict(point):
            suffix = str(int(point["flag"]))
            return proposed["a" + suffix] * point["z"] + proposed["b" + suffix]

        fitted = all(predict(p) == p["y"] for p in [*lab["samples"], payload["measurement"]])
        disagreement = predict(lab["calibration"]) != proposed["forecast"]
        group = counts[step["group"]]
        group["proposals"] += 1
        group["fits_observations"] += int(fitted)
        group["forecast_disagrees"] += int(disagreement)
        group["fits_but_forecast_disagrees"] += int(fitted and disagreement)


def report(folder: Path) -> dict:
    summary = execute(folder, "audit")
    plan = load(folder / "plan.json")
    records = [load(p) for p in sorted(folder.glob("step-*.json"))]
    paid = plan["mode"] == "live"
    booked = [load(p) for p in folder.glob("step-*.reserve")]
    attempts = [r for r in records if r["skip"] is None]
    if len(booked) != (len(attempts) if paid else 0):
        raise ValueError("unaccounted reservation")
    clock = load(folder / "started.json")
    for entry in booked:
        if (entry["input_tokens"] != plan["max_input_per_call"]
                or entry["output_tokens"] != plan["max_output_per_call"]
                or entry["seconds"] != plan["timeout_per_call"]
                or entry["started"] < clock["start"]
                or entry["started"] + entry["seconds"] > clock["deadline"]):
            raise ValueError("reservation outside plan")
    for field in ("input_tokens", "output_tokens"):
        if sum(r[field] for r in booked) > plan["max_" + field]:
            raise ValueError("overspend")
    usage = {k: sum(row.get(k, 0) for row in attempts)
             for k in ("input_tokens", "output_tokens", "request_bytes", "ms")}
    usage.update(reserved=len(booked), skipped=Counter(r["skip"] for r in records if r["skip"]),
                 max_request_bytes=max(r["request_bytes"] for r in records))
    worlds = []
    by_writer = {org: Counter() for org in ("handoff", "solo")}
    for n, specification in enumerate(plan["worlds"]):
        steps = [r for r in records if r["world"] == n]
        check_forecasts(steps, by_writer)
        requests = {r["group"]: r["request"] for r in steps if r["role"] == "read"}
        reads = {name: json.loads(body["input"]) for name, body in requests.items()}
        if ([k for k in reads if k in ARMS] != specification["order"]
                or len({digest(reads[k]["task"]) for k in (*ARMS, "alternative")}) != 1
                or len({digest(reads[k]["history"]) for k in "BCDE"}) != 1):
            raise ValueError("unequal questions, history or order drift")
        second = binding(reads["E"]["task"]["inputs"][1])
        if (reads["E"]["memo"] or reads["E"]["rules"] !=
                [r for r in reads["C"]["rules"] if binding(r) == second]):
            raise ValueError("unexpected E projection")
        saved = load(folder / f"world-{n}.json")
        trial = saved["trial"]
        for org, counts in by_writer.items():
            for event in trial[org]:
                counts["probes"] += int(event["probe"]["y"] is not None)
                counts["redundant"] += int(event["outcome"] == "redundant_probe")
                counts["repeated_previous"] += int(event["repeated"])
                counts["first_predictions_refuted"] += int(event["first_prediction_matched"] is False)
                counts["calibrated"] += int(event["outcome"] == "verified")
        check = trial["readings"]["changed"]
        worlds.append(dict(index=n, family=trial["domain"], elapsed_ms=saved["wall_ms"],
                           main_rules=len(reads["C"]["rules"]), last_only=len(reads["E"]["rules"]),
                           solo_rules=len(reads["alternative"]["rules"]),
                           identical_BCDE=len({digest(requests[k]) for k in "BCDE"}) == 1,
                           primary_records=len(reads["C"]["history"]), memo_bytes=trial["memo_bytes"],
                           memo_ns=trial["memo_ns"], protocol_failures=trial["protocol_failures"],
                           correct={k: v["correct"] for k, v in trial["readings"].items()},
                           old_answer_after_change=check["stale_use"] and
                           check["action"] == trial["readings"]["C"]["action"]))
    return dict(plan=summary["plan"], mode=summary["mode"], model=summary["model"], totals=usage,
                elapsed_ms=sum(summary["world_ms"]), writers=by_writer, worlds=worlds)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(json.dumps(report(parser.parse_args().folder), indent=2))
