"""Офлайн-сверка R1–R5: не вызывает модель, не открывает скрытые эталоны и ключи."""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from experiments.cn_scoring import evaluate

from .protocol import PLAN_DIGEST
from .sandbox import digest, packed, size


def read(path):
    return json.loads(path.read_bytes())


def rows(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def series(directory):
    manifest = read(directory / "manifest.json")
    costs = read(directory / "costs.json")
    metrics = read(directory / "metrics.json")
    count = len(manifest["projects"]) * len(manifest["arms"]) * manifest["steps"] * manifest["repeats"]
    require(count == metrics["assigned"] and manifest["plan_sha256"] == PLAN_DIGEST, "wrong assignment count")
    ledger = list(directory.glob("trials.jsonl*"))
    require(len(ledger) == 1, "wrong ledger count")
    for key, path in (("manifest_sha256", directory / "manifest.json"), ("trials_sha256", ledger[0])):
        require(metrics[key] == costs[key] == digest(path.read_bytes()), key + " mismatch")
    record = dict(series=manifest["series"], level=manifest["level"], assigned=count, **costs["total"],
                  manifest_sha256=metrics["manifest_sha256"], trials_sha256=metrics["trials_sha256"],
                  elapsed_ms=sum(r["elapsed_ms"]["total"] for r in costs["arms"].values()))
    if "B7" in manifest["arms"]:
        check = evaluate(directory, directory.parent / "dev-truth.jsonl")
        require(check["costs"]["total"] == costs["total"], "cost drift")
        require(check["metrics"]["arms"] == metrics["arms"], "arm drift")
        trials = rows(ledger[0])
        record.update(candidate=manifest["arms"]["B7"], encoder_tokens=sum(r["encoder_tokens"] for r in trials),
                      encoder_calls=sum(r["encoder_calls"] for r in trials),
                      fields={arm: dict(first=r["stages"]["first"]["correct"],
                                        filtered=r["stages"]["filtered"]["correct"], final=r["solved"])
                              for arm, r in metrics["arms"].items()},
                      errors=sum(r["status"] != "ok" for r in trials),
                      wait_ms=sum(r["wait_ms"] for r in trials))
    else:
        status = read(directory / "run.json")
        require(status["trials_sha256"] == metrics["trials_sha256"] and status["assigned"] == count, "R3 drift")
        record.update(wall_seconds=status["wall_seconds"], errors=status["errors"])
    return record


def receipts(root):
    folder = root / "reader"
    config = read(folder / "config.json")
    require(config["plan_sha256"] == PLAN_DIGEST, "foreign provider plan")
    known = {}
    files = set(folder.glob("result-*.json"))
    for source in sorted(folder.glob("request-*.json")):
        req = read(source)
        name = req["assignment"]
        require(req["config"] == digest(packed(config)), "provider config mismatch")
        key = digest(packed(name))
        receipt = folder / f"result-{key}.json"
        require(name not in known and source.name == f"request-{key}.json" and receipt in files,
                "duplicate, missing or misbound receipt")
        files.remove(receipt)
        item = read(receipt)
        require(item["request"] == digest(packed(req)) and item["checksum"] == digest(packed(item["response"])),
                "request/response drift")
        response = item["response"]
        require(response["usd"] is not None, "unresolved cost")
        known[name] = (req, response)
    require(not files and len(known) <= config["max_calls"], "orphan receipts or exceeded limit")
    return config, known


def split_cost(recordset):
    return dict(calls=len(recordset), **{
        key: round(sum(resp[key] for _, resp in recordset), 9)
        for key in ("usd", "tokens_in", "tokens_out", "wait_ms")
    })


def diagnose(root):
    config, known = receipts(root)
    folder = root / "f"
    reader = rows(folder / "r2-reader/trials.jsonl")
    frozen = folder / "r2-pinned-shared"
    control = {(r["step"], r["arm"]): r for r in rows(frozen / "trials.jsonl")}
    truth = {r["step"]: r["correct"][0].split(":") for r in rows(folder / "dev-truth.jsonl")}
    models, errors, correct_intent = Counter(), Counter(), 0
    used = []
    for row in reader:
        key = row["assignment"]
        req, response = known.pop(key)
        used.append((req, response))
        require(row["usd"] == response["usd"]
                and row["tokens_in"] == response["tokens_in"] + row["encoder_tokens"]
                and row["tokens_out"] == response["tokens_out"]
                and row["response_sha256"] == response["response_sha256"], "usage mismatch")
        shared = control[row["step"], row["arm"]]
        step = read(frozen / "first" / (shared["assignment"] + ".json"))
        prompt = step["question"] + "\n" + packed(step["view"]).decode()
        require(row["prompt_sha256"] == shared["prompt_sha256"] == digest(prompt.encode()), "prompt drift")
        payload = dict(model=config["model"], input=prompt, reasoning={"effort": config["effort"]}, store=False,
                       service_tier="default", max_output_tokens=config["max_output"],
                       prompt_cache_options={"mode": "explicit"})
        require(digest(packed(payload)) == req["payload"], "different request")
        models[(response["reported_model"], response["reported_effort"])] += 1
        decision = json.loads(response["text"])
        action, field, reason = truth[row["step"]]
        correct_intent += (decision["action"], decision["reason"]) == (action, reason)
        if decision["field"] != field:
            errors[decision["field"]] += 1
    require(all(key.startswith("e2-") for key in known), "unclassified API calls")
    return dict(api_all=split_cost(used + list(known.values())), api_r2=split_cost(used),
                api_e2=split_cost(list(known.values())), verified_prompts=len(reader),
                action_reason_only=correct_intent, invalid_subjects=errors, posthoc_not_rescored=True,
                reported=[dict(model=m, effort=e, calls=n) for (m, e), n in models.items()])


def audit(root):
    require(digest((root / "plan.json").read_bytes()) == PLAN_DIGEST, "plan mismatch")
    folder = root / "f"
    r2 = {name: series(folder / name) for name in ("r2-shared", "r2-pinned-shared", "r2-raw", "r2-reader")}
    require(len({r2[name]["candidate"] for name in ("r2-pinned-shared", "r2-raw", "r2-reader")}) == 1,
            "incompatible paired source")
    r3 = {name: series(root / "e5" / name) for name in ("pilot/common", "pilot/own", "long/common", "long/own")}
    history = rows(folder / "history/trials.jsonl")
    require(len(history) == read(folder / "history/plan.json")["assignments"], "history coverage")
    dialogues = {}
    for split in ("oracle", "s", "m"):
        info = read(folder / f"long-{split}.json")
        require(info["complete"] and len(info["rows"]) == 500, "incomplete LongMemEval")
        dialogues[split] = dict(rows=500, elapsed_ms=info["elapsed_ms"], sha256=info["expected"][2])
    proxies = read(folder / "proxies.json")
    ext = dict(longmem=dialogues, swe_demo_ms=read(folder / "swe-demo.json")["elapsed_ms"],
               proxy_ms={k: v["elapsed_ms"] for k, v in proxies.items() if isinstance(v, dict)},
               history_ms=sum(r["elapsed_ms"] for r in history), history_assignments=len(history),
               calls=0, usd=0, tokens=0, human_minutes=None)
    return dict(schema="cn.f.audit/1", plan_sha256=PLAN_DIGEST, r2=r2, r3=r3, r4=ext,
                reader=diagnose(root), r1_r5=dict(api_calls=0, usd=0, human_minutes=None),
                accounting="API all = R2 + E2. Do not add API to R2 totals again. Encoder counts included in R2.",
                development_costs=None, observations_bytes=sum(size(folder / name) for name in r2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = audit(args.root)
    if args.out:
        with args.out.open("xb") as file:
            file.write(packed(result) + b"\n")
    print(json.dumps(result["reader"], indent=2))
