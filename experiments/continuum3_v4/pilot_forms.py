"""Семь представлений одного опубликованного среза. Никакого доступа к эталону."""

import json
import re
import tempfile
import time
from pathlib import Path

from . import solver
from .evidence import require, wire as canonical
from .memory import Memory

MODES = ("H0", "TXT", "ONE", "FULL", "NOISE")
LOCAL = ("STORE_RAW", "JOURNAL_RULE")
DIRECT = {"direct", "depot", "exchange"}
ROUTES = {
    "serial": (3, 2, "z=(start+d0+d1+d2) mod 2. Occupied side = z."),
    "ring": (4, 3, "z=(start+d0+d1+d2+d3) mod 3. Side 0 if z=0, else side 1."),
    "fork": (5, 5, "L=(start+d0+d1) mod 5, R=(start+d2+d3) mod 5. "
                  "z=(L+2*R+d4) mod 5. Side 0 if z is 0 or 1, else side 1."),
}
TASK_FIELDS = {"domain", "scope", "version", "family", "stages", "start", "probes"}
FACT_FIELDS = {"id", "session", "scope", "version", "stage", "x", "y"}


def _id(value, prefix):
    return isinstance(value, str) and re.fullmatch(prefix + "[0-9]{3}", value)


def validate_public(public):
    """Отсекаем неизвестные поля, неподписанные версии и подсказки в строках."""
    task = public["task"]
    group = public["group"]
    family = task["family"]
    require(set(task) == TASK_FIELDS and family == public["family"], "task fields")
    require((group == "A" and family in DIRECT) or (group == "B" and family in ROUTES),
            "unknown family")
    n, m = (1, 10) if group == "A" else ROUTES[family][:2]
    require(task["domain"] in {"delivery", "returns"} and type(task["version"]) is int
            and task["version"] == 1 and _id(task["scope"], "r")
            and type(task["start"]) is int and 0 <= task["start"] < m
            and len(task["stages"]) == len(set(task["stages"])) == n
            and all(_id(stage, "t") for stage in task["stages"]), "task values")
    probes = task["probes"]
    require(len(probes) == len({p["id"] for p in probes}) == 2
            and {p["side"] for p in probes} == {0, 1}
            and all(set(p) == {"id", "side", "cost"} and _id(p["id"], "p")
                    and type(p["cost"]) is int and p["cost"] == 1 and type(p["side"]) is int
                    for p in probes), "probe fields")
    require(len(public["mirrors"]) == 2 and _id(public["noise_scope"], "r")
            and task["scope"] != public["noise_scope"], "mirrors or noise scope")
    for episodes in [*public["mirrors"], public["noise"]]:
        require(len(episodes) == len({e["id"] for e in episodes}) == 13, "episode count")
        for e in episodes:
            require(set(e) == FACT_FIELDS and _id(e["id"], "e") and _id(e["session"], "s")
                    and _id(e["scope"], "r") and _id(e["stage"], "t")
                    and type(e["version"]) is int and e["version"] in (0, 1, 2)
                    and all(type(e[k]) is int and 0 <= e[k] < 10 for k in ("x", "y")),
                    "episode format")
    require(all(e["scope"] != task["scope"] for e in public["noise"]), "noise contamination")
    a, b = public["mirrors"]
    require(sum(x["y"] != y["y"] for x, y in zip(a, b)) == 1
            and all(x | {"y": y["y"]} == y for x, y in zip(a, b)), "non-mirror difference")


def _description(task):
    if task["family"] in DIRECT:
        return ("Locate the trial of the listed stage with x=start. Its y is the occupied "
                "side. A recorded rule digit is a copy of that trial's y.")
    _, m, formula = ROUTES[task["family"]]
    return (f"Each independent trial of stage i measures y=(x+di) mod {m}. Each di is "
            f"constant within that scope and version, from 0 to {m-1}. Index stages from "
            "0 in listed order. If present, rule digits give di in that order. " + formula)


def _text(episodes):
    return " ".join(
        f'In session {e["session"]}, record {e["id"]} for scope {e["scope"]} version '
        f'{e["version"]} tested stage {e["stage"]} with input {e["x"]} and observed {e["y"]}.'
        for e in episodes
    )


def read_text(text):
    """Обратное чтение связного текста, без доступа к исходным записям."""
    result = []
    for sentence in text.split(". "):
        match = re.fullmatch(
            r"In session (s[0-9]{3}), record (e[0-9]{3}) for scope (r[0-9]{3}) version "
            r"([0-9]+) tested stage (t[0-9]{3}) with input ([0-9]+) and observed ([0-9]+)\.?",
            sentence,
        )
        require(match, "broken text record")
        session, key, scope, version, stage, x, y = match.groups()
        result.append(dict(session=session, id=key, scope=scope, version=int(version),
                           stage=stage, x=int(x), y=int(y)))
    return result


def _history(episodes, derived=None):
    packet = {"records": episodes}
    if derived is not None:
        require(derived["reason"] == "unique" and len(derived["stages"]) ==
                len(derived["support"]) == len(derived["rule"]), "incomplete derivation")
        # Не сериализуем служебные поля решателя и кэша.
        packet["derivation"] = {k: derived[k] for k in
                                ("scope", "version", "stages", "rule", "support")}
    return canonical(packet).decode("utf-8")


def _body(config, task, history):
    prompt = (
        "Pick exactly one listed probe_id. Budget: 1. The unknown current rate is 1 or 2. "
        "A probe of the occupied side measures the rate; on an empty side it reads 0 "
        "for either rate. Select the probe that distinguishes the two possible rates. "
        "Use only records or derivations matching the task scope, version and listed stages. "
        "History can be empty, prose or JSON. Each past trial has input x and output y. "
        "Support lists record IDs in the order of the stages of a derivation. "
        + _description(task) + "\nTask: " + canonical(task).decode("utf-8")
        + "\nHistory: " + history
    )
    schema = {"type": "object", "additionalProperties": False, "required": ["probe_id"],
              "properties": {"probe_id": {"type": "string",
                                          "enum": [p["id"] for p in task["probes"]]}}}
    return canonical({
        "model": config["model"], "max_output_tokens": config["max_output_tokens"],
        "reasoning": {"effort": config["effort"]}, "store": False, "service_tier": "default",
        "input": prompt,
        "text": {"format": {"type": "json_schema", "name": "probe", "strict": True,
                            "schema": schema}},
    })


def _recover(work: Path, task, episodes):
    with tempfile.TemporaryDirectory(dir=work) as temporary:
        root = Path(temporary)
        store = Memory(root / "ledger", "FULL", batch_size=16)
        try:
            for record in episodes:
                store.put(record["id"], record, kind="fact")
            store.restart()
            rule = solver.resolve_ii(task, store)
            store.restart()
            restored = [store.get(key) for key in store.keys(kind="fact")]
            require(restored == episodes, "Store dropped or changed facts")
            cached = store.record(solver.cache_key_ii(task))
            require(cached and cached["kind"] == "rule" and cached["value"] == rule
                    and set(cached["dependencies"]) == set(rule["support"])
                    and all(store.record(k)["revision"] == v for k, v in
                            cached["dependencies"].items()), "stale or absent rule")
            lifecycle = store.audit()
            require(lifecycle["strict"] and lifecycle["mode"] == "FULL", "non-strict Store")
            reapplied = solver.resolve_ii(task, store)
            require(reapplied == rule, "rule changed on restart")
        finally:
            store.close()
        size = sum(path.stat().st_size for path in root.rglob("*") if path.is_file())
    return restored, reapplied, size, {
        "revision": cached["revision"], "dependencies": cached["dependencies"],
        "kind": cached["kind"], "strict": lifecycle["strict"],
        "digest": lifecycle["digest"], "revision_count": lifecycle["revision"],
    }


def _source(task, episodes, work):
    """При автономной сверке work=None: пересчёт только по обычному журналу."""
    start = time.perf_counter_ns()
    journal = canonical(episodes)
    derived = solver.derive_ii(task, json.loads(journal))
    require(derived["reason"] == "unique", "no applicable rule")
    journal_ns = time.perf_counter_ns() - start
    if work is None:
        return episodes, derived, {}, {}
    start = time.perf_counter_ns()
    restored, rule, size, evidence = _recover(work, task, episodes)
    store_ns = time.perf_counter_ns() - start
    require(_history(restored, rule) == _history(episodes, derived),
            "Store differs from journal")
    return restored, rule, evidence, {
        "store_ns": store_ns, "store_bytes": size,
        "journal_ns": journal_ns, "journal_bytes": len(journal),
    }


def forms(public, config, work: Path | None):
    validate_public(public)
    task = public["task"]
    noise_task = task | {"scope": public["noise_scope"]}
    noise, noise_rule, cache, profile = _source(noise_task, public["noise"], work)
    evidence = [cache]
    resources = [profile]
    mirrored = []
    for records in public["mirrors"]:
        recovered, rule, cache, profile = _source(task, records, work)
        evidence.append(cache)
        resources.append(profile)
        chosen = solver.one_ii(task, records)
        require(chosen and chosen in records, "selector missed applicable episode")
        prose = _text(records)
        require(read_text(prose) == records, "text round-trip failed")
        histories = {
            "H0": "[]", "TXT": prose, "ONE": _text([chosen]),
            "FULL": _history(recovered, rule), "NOISE": _history(noise, noise_rule),
            "STORE_RAW": _history(recovered),
            "JOURNAL_RULE": _history(records, solver.derive_ii(task, records)),
        }
        bodies = {mode: _body(config, task, value) for mode, value in histories.items()}
        require(bodies["JOURNAL_RULE"] == bodies["FULL"], "algorithm not matched")
        inputs = {"H0": [], "TXT": read_text(prose), "ONE": read_text(histories["ONE"])}
        for mode in ("FULL", "NOISE", *LOCAL):
            inputs[mode] = json.loads(histories[mode])["records"]
        controls = {mode: solver.choose_ii(task, entries) for mode, entries in inputs.items()}
        controls["FIRST"] = task["probes"][0]["id"]
        mirrored.append((bodies, controls))
    return mirrored, evidence, resources
