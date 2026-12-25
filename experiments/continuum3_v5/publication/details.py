"""Вторичные срезы и наблюдаемый контрпример. Не используются для выбора победителя."""
from collections import Counter, defaultdict
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile
import gzip
import json
import lzma

import numpy as np

from ..stats.bounds import bounded_ci, effect, bootstrap
from ..worlds import generate
from .routes import encode


def rows(path):
    opener = {".xz": lzma.open, ".gz": gzip.open}.get(path.suffix, open)
    with opener(path, "rb") as stream:
        yield from map(json.loads, stream)


def contrast(metric, observations):
    pairs = np.asarray(list(observations), dtype=float)
    return dict(n=len(pairs), effect=effect(metric, pairs),
                descriptive95=bounded_ci(metric, pairs, .025))


def applicability(data):
    src = data / "tables/I"
    output = {}
    for panel in [src / "stats.jsonl", *sorted(src.glob("vs-*.jsonl"))]:
        by_metric = defaultdict(list)
        for record in rows(panel):
            by_metric[record["metric"]].append([record["a"], record["b"]])
        output[record["baseline"]] = {k: contrast(k, v) for k, v in by_metric.items()}
    return output


def evidence(data):
    directory = data / "runs/II"
    manifest = json.loads((directory / "events.json").read_bytes())
    totals = defaultdict(list)
    for name in sorted(manifest["parts"]):
        projects = defaultdict(Counter)
        for r in rows(directory / name):
            if r["metric"] is not None:
                key = r["arm"], r["project"], r["metric"]
                projects[key][r["family"]] += int(r["solved"])
                projects[key][r["family"] + "_n"] += 1
        for key, counts in sorted(projects.items()):
            arm, project, metric = key
            value = sum(counts[g] / counts[g + "_n"] for g in ("mesh", "ring")) / 2
            totals[metric, arm].append((project, value))
    result = {}
    for (metric, arm), scores in sorted(totals.items()):
        if arm == "PROV":
            continue
        def pairs():
            for (p, x), (q, y) in zip(totals[metric, "PROV"], scores, strict=True):
                if p != q:
                    raise ValueError("unmatched evidence projects")
                yield [x, y]
        result.setdefault(metric, {})[arm] = contrast(metric, pairs())
    return result


def models(data):
    directory = data / "checks/III"
    paired = defaultdict(Counter)
    details = {}
    for r in rows(directory / "branches.jsonl"):
        if r["returned"] != "all":
            continue
        key = r["role"], r["branch"], r["variant"]
        counter = paired[key]
        for k in ("sent", "valid", "correct", "n", "mirror_dispatched", "mirror_refusal",
                  "mirror_false_confidence", "mirror_supported", "mirror_required_refusal"):
            counter[k] += r.get(k, 0)
        for k in ("usd", "elapsed_s", "cached_tokens", "input_tokens",
                  "output_tokens", "visible_output_tokens", "reasoning_tokens"):
            counter[k] += Decimal(r[k + "_known_sum"])
    for key, counter in sorted(paired.items()):
        detail = {k: str(v) if isinstance(v, Decimal) else v for k, v in counter.items()}
        detail["observed_usd_per_correct"] = (
            str(counter["usd"] / counter["correct"]) if counter["correct"] else None)
        details[":".join(key)] = detail
    # Это журнал открытого пилота. Числитель включает только известные расходы;
    # заранее не отправленные назначения не получают выдуманного чека.
    return details


def sample_pair(group, trials):
    # Один и тот же наблюдаемый вход, резерв и задача. Меняется только истинный адрес.
    for pos in sorted(group):
        record = group[pos]
        h = record["private"]
        if h["signal_kind"] != "reliable" or not h["changed"] or h["value_changed"]:
            continue
        for other in sorted(group):
            twin = group[other]
            u = twin["private"]
            if (u["signal_kind"] != "false" or u["changed"] or u["value_changed"]
                    or u["current"] != h["current"] or twin["visible"] != record["visible"]):
                continue
            left, right = trials[pos], trials[other]
            fields = ("FULL:1", "OLD:1", "INDEX:1", "FULL:2")
            if left["view"] != right["view"]:
                raise ValueError("unmatched twin views")
            def excerpt(trial, hidden):
                return dict(case=trial["case"], signal_kind=hidden["signal_kind"],
                            actual=hidden["actual"], changed=hidden["changed"],
                            runs={k: trial["runs"][k] for k in fields})
            return dict(project=record["project"], view=left["view"], visible=record["visible"],
                        reliable=excerpt(left, h), misleading=excerpt(right, u))
    raise ValueError("no matched pair")


def routing(data):
    config = json.loads((data / "prereg.json").read_bytes())["studies"]["IV"]
    expected = json.loads((data / "assignments/locks/IV-assignments.json").read_bytes())
    worlds = defaultdict(dict)
    for w in generate("IV", "final", config["seed"], config["n"]):
        worlds[w["project"]][w["case"]] = w
    if sum(map(len, worlds.values())) != expected["check"]["distinct_cases"]:
        raise ValueError("IV size")
    result = defaultdict(list)
    example = None
    with ZipFile(data / "runs/IV/compact.zip") as packed:
        for project, group in sorted(worlds.items()):
            records = packed.read(project + ".jsonl").splitlines()
            trials = {r["case"]: r for r in map(json.loads, records)}
            if len(records) != len(group) or group.keys() != trials.keys():
                raise ValueError("IV lost case")
            if example is None:
                example = sample_pair(group, trials)
            answers = defaultdict(Counter)
            for case, record in group.items():
                h, trial = record["private"], trials[case]
                if sha256(encode(record["visible"])).hexdigest() != trial["view"]:
                    raise ValueError("IV wrong view")
                regime = h["signal_kind"] + ("/moved" if h["changed"] else "/same")
                for name, run in trial["runs"].items():
                    if name.endswith(":1"):
                        answers[regime][name] += int(run["executed"] is not None)
                answers[regime]["n"] += 1
            for regime, tally in answers.items():
                for baseline in tally.keys() - {"FULL:1", "n"}:
                    result[regime, baseline].append(
                        (tally["FULL:1"] / tally["n"], tally[baseline] / tally["n"]))
    # Лишь после первичной сверки: без ошибок исполнения успех равен исполнению.
    if json.loads((data / "tables/IV/summary.json").read_bytes())["totals"]["errors"]:
        raise ValueError("IV execution errors require separate treatment")
    return {"matched_twin": example, "rates": {
        name + "/" + arm: contrast("IV", values) for (name, arm), values in sorted(result.items())}}


def architecture(data):
    projects = {p["project"]: p for p in rows(data / "assignments/V/projects.jsonl")}
    groups = defaultdict(list)
    for entry in rows(data / "runs/V/stats.jsonl"):
        project = projects[entry["project"]]
        for field in project["profile"]:
            groups[str(field)].append([entry["a"], entry["b"]])
    slices = {}
    for key, items in sorted(groups.items()):
        pairs = np.asarray(items)
        # Малые подгруппы не заменяют подтверждающий результат по V.
        slices[key] = dict(n=len(pairs), effect=effect("V", pairs),
                           bootstrap_sensitivity_only=bootstrap("V", pairs, .025))
    events = Counter()
    for project in projects.values():
        events.update(project["op_counts"])
    return dict(profiles=slices, objects_once=sum(r["objects"] for r in projects.values()),
                logical_changes_once=sum(r["logical_changes"] for r in projects.values()),
                operations_once=dict(events))


def calculate(data, study):
    return {"I": applicability, "II": evidence, "III": models, "IV": routing,
            "V": architecture}[study](data)


if __name__ == "__main__":
    from argparse import ArgumentParser

    parser = ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("study", choices=("I", "II", "III", "IV", "V"))
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    record = calculate(args.data, args.study)
    with args.output.open("xb") as target:
        target.write((json.dumps(record, sort_keys=True, ensure_ascii=False,
                                 allow_nan=False, indent=2) + "\n").encode())
    print(args.study, sha256(args.output.read_bytes()).hexdigest())
