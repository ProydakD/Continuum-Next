"""Сборка, фиксация и автономная проверка плана II."""

import hashlib
import json
import math
import os
import re
from collections import Counter
from datetime import date
from decimal import Decimal, ROUND_CEILING
from pathlib import Path

from .evidence import digest
from .judge import audit_ii
from .pilot_forms import LOCAL, MODES, canonical, forms, require

_REQUIRED = {
    "model", "effort", "max_output_tokens", "transport", "input_usd_per_million",
    "output_usd_per_million", "tariff_url", "tariff_date", "overhead",
    "timeout_seconds", "margin_percent",
}
_BPE = "fb374d419588a4632f3f557e76b4b70aebbca790"
_BPE_HASH = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"


def sha(content):
    return hashlib.sha256(content).hexdigest()


def _validate_config(config):
    require(_REQUIRED <= set(config) <= _REQUIRED | {"cached_usd_per_million"},
            "unexpected/missing pilot setting")
    require(config["transport"] in {"api", "mock"}
            and re.fullmatch(r"[a-zA-Z0-9._-]+", config["model"])
            and config["effort"] in {"none", "minimal", "low", "medium", "high", "xhigh"},
            "invalid pilot setting")
    for k in ("input_usd_per_million", "cached_usd_per_million", "output_usd_per_million"):
        rate = config.get(k, config["input_usd_per_million"])
        require(type(rate) in (float, int) and math.isfinite(rate) and rate > 0, "invalid tariff")
    require(config.get("cached_usd_per_million", 0) <= config["input_usd_per_million"],
            "cache not covered by estimate")
    for k in ("max_output_tokens", "overhead", "timeout_seconds", "margin_percent"):
        require(type(config[k]) is int and config[k] > 0, f"invalid {k}")
    require(date.fromisoformat(config["tariff_date"]).isoformat() == config["tariff_date"]
            and config["tariff_url"].startswith("https://"), "tariff provenance")


def _tokenizer():
    # Не вызываем get_encoding на пустом, устаревшем или повреждённом кэше:
    # его штатный путь восстановления опирается на сеть.
    directory = os.getenv("TIKTOKEN_CACHE_DIR")
    if not directory or not (Path(directory) / _BPE).is_file():
        return None, {"encoding": None, "unit": "byte-proxy"}
    require(sha((Path(directory) / _BPE).read_bytes()) == _BPE_HASH, "bad tokenizer cache")
    try:
        import tiktoken
    except ModuleNotFoundError as exc:
        if exc.name != "tiktoken":
            raise
        return None, {"encoding": None, "unit": "byte-proxy"}

    return tiktoken.get_encoding("o200k_base"), {
        "encoding": "o200k_base", "version": tiktoken.__version__, "sha256": _BPE_HASH,
    }


def price(config, inputs, outputs, cached=0):
    """Цена по квитанции до внешних сборов. Без промежуточного округления."""
    uncached_rate = config["input_usd_per_million"]
    cached_rate = config.get("cached_usd_per_million", uncached_rate)
    return ((inputs - cached) * Decimal(str(uncached_rate))
            + cached * Decimal(str(cached_rate))
            + outputs * Decimal(str(config["output_usd_per_million"]))) / 1_000_000


def _estimate(slots, config):
    calls = len(slots)
    inputs = sum(s["input_cap"] for s in slots)
    outputs = calls * config["max_output_tokens"]
    ceiling = price(config, inputs, outputs) * (100 + config["margin_percent"]) / 100
    return {
        "requests": calls, "input_tokens": inputs, "output_tokens": outputs,
        "seconds": calls * config["timeout_seconds"],
        "usd": float(ceiling.quantize(Decimal("0.01"), rounding=ROUND_CEILING)),
    }


def _balance(worlds):
    """На полной панели каждый столбец улик — перестановка 13 позиций."""
    require(1 <= len(worlds) <= 26, "expected up to 26 projects")
    for k in ("project", "scope"):
        values = [p["project"] if k == "project" else p["task"]["scope"] for p, _ in worlds]
        require(len(set(values)) == len(worlds), "duplicate " + k)
    domains = Counter()
    positions = {}
    judges = {}
    for public, private in worlds:
        report = audit_ii(public, private)
        require(report["valid"], "invalid II mirror")
        judges[public["project"]] = report
        group = public["group"]
        domains[group, public["task"]["domain"]] += 1
        lookup = {record["id"]: i for i, record in enumerate(public["mirrors"][0])}
        ids = private["mirrors"][0]["support"]
        row = [report["changed_index"], *(lookup[key] for key in ids)]
        positions.setdefault(group, []).append(row)
    for group, rows in positions.items():
        require(all(len(set(col)) == len(rows) for col in zip(*rows, strict=True)),
                "repeated clue position")
    if len(worlds) == 26:
        require(sorted(domains.values()) == [6, 6, 7, 7] and
                sum(domains[g, "delivery"] for g in "AB") == 13, "unbalanced domains")
    return judges, {
        "groups": {g: len(rows) for g, rows in positions.items()},
        "domains": {f"{g}:{d}": n for (g, d), n in domains.items()},
        "positions": positions,
    }


def _dimensions(body, enc):
    prompt = json.loads(body)["input"]
    return {
        "bytes": len(body), "prompt_bytes": len(prompt.encode("utf-8")),
        "tokens": len(enc.encode_ordinary(body.decode("utf-8"))) if enc else None,
        "prompt_tokens": len(enc.encode_ordinary(prompt)) if enc else None,
    }


def _render(worlds, config, phase, work, tokenizer):
    _validate_config(config)
    require(phase in ("open", "check", "final"), "pilot phase")
    judges, balance = _balance(worlds)
    enc, encoding = tokenizer
    slots, assignments, extra = [], [], []
    primary, local, controls, caches, resources = {}, {}, [], {}, {}
    for index, (public, private) in enumerate(worlds):
        project = public["project"]
        task = public["task"]
        mirrored, caches[project], resources[project] = forms(public, config, work)
        ids = {}
        for mirror, (bodies, choices) in enumerate(mirrored):
            # Контроль после фиксации представления. Сам рендер не читает private.
            prompt = json.loads(bodies["FULL"])["input"]
            packet = json.loads(prompt.split("\nHistory: ", 1)[1])
            truth = private["mirrors"][mirror]
            require(packet["derivation"] == {
                "scope": task["scope"], "version": task["version"], "stages": task["stages"],
                "rule": truth["rule"], "support": truth["support"],
            }, "wrong or over-informative rule")
            common = {
                "series": phase, "project": project, "group": public["group"],
                "domain": task["domain"], "task": digest(task), "step": 1, "mirror": mirror,
            }
            controls.append(common | {"proposals": choices})
            for mode in MODES + LOCAL:
                body = bodies[mode]
                key = sha(body)
                out = local if mode in LOCAL else primary
                out[key] = body
                ids[mirror, mode] = key
                row = common | {"branch": mode, "sha256": key}
                if mode in LOCAL:
                    extra.append(row | _dimensions(body, enc))
                else:
                    assignments.append(row | {"slot_id": "ii-" + key})
        for mode in ("H0", "NOISE"):
            require(ids[0, mode] == ids[1, mode], "history-free mirrors diverged")
        seen = {}
        # Циклические сдвиги по пяти формам, смена первого зеркала между проектами.
        for half in range(2):
            # Порядок 0,1,1,0 не дублирует чередование доставки и возвратов.
            mirror = (index + index // 2 + half) % 2
            start = (index + 2 * half) % len(MODES)
            for mode in MODES[start:] + MODES[:start]:
                key = ids[mirror, mode]
                if key in seen:
                    require(mode == seen[key] and mode in ("H0", "NOISE", "ONE"), "slot collision")
                    continue
                seen[key] = mode
                lengths = _dimensions(primary[key], enc)
                # Байт — консервативная верхняя оценка сериализации текста в BPE.
                slots.append({
                    "slot_id": "ii-" + key, "sha256": key, **lengths,
                    "input_cap": lengths["bytes"] + config["overhead"],
                })
        require(7 <= len(seen) <= 8, "wrong deduplication")
        dims = {slot["sha256"]: slot for slot in slots[-len(seen):]}
        for mode in ("TXT", "ONE", "FULL"):
            for field in ("bytes", "tokens", "prompt_tokens", "prompt_bytes"):
                require(dims[ids[0, mode]][field] == dims[ids[1, mode]][field],
                        f"mirror length mismatch: {mode} {field}")
        for field in ("bytes", "tokens", "prompt_tokens", "prompt_bytes"):
            require(dims[ids[0, "FULL"]][field] == dims[ids[0, "NOISE"]][field],
                    f"noise length mismatch: {field}")
    require(len(primary) == len(slots) <= 208, "cross-project duplicate request")
    plan = {
        "protocol": "continuum.transfer/4-II", "phase": phase, "config": config,
        "worlds_sha256": digest(worlds), "judges_sha256": digest(judges),
        "controls_sha256": digest(controls), "tokenizer": encoding, "balance": balance,
        "assignments": assignments, "local_assignments": extra, "slots": slots,
        "estimate": _estimate(slots, config),
    }
    return plan, primary, local, controls, caches, resources, judges


def write_plan(work: Path, worlds, config, phase):
    work.mkdir(parents=True, exist_ok=True)
    require(not any(work.iterdir()), "prepare requires an empty directory")
    plan, requests, local, controls, caches, resources, _ = _render(
        worlds, config, phase, work, _tokenizer(),
    )
    for name, bodies in (("requests", requests), ("local", local)):
        (work / name).mkdir()
        for key, body in bodies.items():
            (work / name / (key + ".json")).write_bytes(body)
    plan["store_sha256"] = digest(caches)
    plan["plan_sha256"] = digest(plan)
    for name, value in (("store", caches), ("controls", controls), ("resources", resources),
                        ("plan", plan)):
        (work / (name + ".json")).write_bytes(canonical(value))
    return plan


def _json(path):
    raw = path.read_bytes()
    value = json.loads(raw)
    require(canonical(value) == raw, "noncanonical " + path.name)
    return value


def read_plan(work, expected=None):
    plan = _json(work / "plan.json")
    recorded = plan.pop("plan_sha256")
    require(recorded == digest(plan) and (expected is None or expected == recorded),
            "pilot plan changed")
    plan["plan_sha256"] = recorded
    _validate_config(plan["config"])
    slots = plan["slots"]
    ids = {s["slot_id"] for s in slots}
    require(0 < len(ids) == len(slots) <= 208
            and ids == {a["slot_id"] for a in plan["assignments"]}, "missing or duplicate slot")
    require(_estimate(slots, plan["config"]) == plan["estimate"], "estimate changed")
    for name, rows in (("requests", slots), ("local", plan["local_assignments"])):
        hashes = {s["sha256"] for s in rows}
        require({p.name for p in (work / name).iterdir()} == {h + ".json" for h in hashes},
                "missing or extra body")
        for key in hashes:
            require(sha((work / name / (key + ".json")).read_bytes()) == key, "body changed")
    for stem in ("controls", "store"):
        require(sha((work / (stem + ".json")).read_bytes()) == plan[stem + "_sha256"],
                f"changed {stem}")
    return plan


def verify(work, worlds, expected=None):
    plan = read_plan(work, expected)
    require(digest(worlds) == plan["worlds_sha256"], "worlds changed")
    tokenizer = _tokenizer() if plan["tokenizer"]["encoding"] else (None, plan["tokenizer"])
    require(tokenizer[1] == plan["tokenizer"], "restore frozen tokenizer and cache")
    rebuilt, _, _, controls, _, _, judges = _render(
        worlds, plan["config"], plan["phase"], None, tokenizer,
    )
    rebuilt["store_sha256"] = plan["store_sha256"]
    require(digest(rebuilt) == plan["plan_sha256"], "different replay")
    return plan, controls, judges
