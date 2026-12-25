"""V. Замороженная история, новая сессия и одна независимая проба на вариант."""

import json
from collections import deque
from pathlib import Path
import subprocess
import sys
from time import perf_counter_ns

from .evidence import digest, require, save, wire
from .judge import audit_v, judge_v, observe_v
from .transfer_engine import RULES, certified, combine, decide, infer, metadata, predict, presentation
from .transfer_reader import BRANCHES, PRIMARY, STORES, VIEWS, open_memory, snapshot
from .transfer_report import aggregate, replay


def _source(public, name):
    if name == "EMPTY":
        return None, []
    history = public["donor" if name == "DONOR" else "source"]
    spec = {k: v for k, v in history.items() if k != "episodes"}
    facts = [dict(e, scope=spec["scope"], version=spec["version"]) for e in history["episodes"]]
    if name == "NOISY" or name.startswith("WITHOUT_"):
        # Чужая область, без копии ответа из исходной истории, те же байты.
        noise = dict(id="z001", session="z002", scope="z003", version=spec["version"],
                     band=1, left=12, right=23)
        noise["y"] = combine(spec["mechanism"], noise, 0)
        require(all(len(wire(f)) == len(wire(noise)) for f in facts), "V: unequal ablation")
        facts = [f for f in facts if name != "WITHOUT_" + str(f["band"])] + [noise]
    return spec, facts


def _freeze(public, root):
    histories, profiles = {}, {}
    for name in STORES:
        start = perf_counter_ns()
        spec, facts = _source(public, name)
        with open_memory(root, name) as memory:
            require(not memory.keys(), "V: old snapshot")
            revisions = {}
            for fact in facts:
                revisions[fact["id"]] = memory.put(fact["id"], fact, metadata=dict(
                    source=fact["session"], version=fact["version"], scope=fact["scope"],
                    conditions="synthetic", sha256=digest(fact)))
            written = perf_counter_ns()
            item = snapshot(memory, spec)
            hypothesis = item["hypothesis"]
            if hypothesis and hypothesis["rule"] and name not in ("INDEX", "NO_CACHE"):
                memory.put("hypothesis", hypothesis, kind="rule",
                           dependencies={k: revisions[k] for k in hypothesis["support"]},
                           metadata=dict(spec, conditions="synthetic", source="V:enumeration"))
                item = snapshot(memory, spec)
            inferred = perf_counter_ns()
            receipt = memory.audit()
            histories[name] = dict(snapshot=item, revisions=revisions, sha256=digest(item),
                                   journal=receipt["digest"], mode=receipt["mode"], strict=receipt["strict"])
            profiles[name] = dict(bytes=receipt["bytes"], events=receipt["events"],
                                  publish_ns=written - start, infer_ns=inferred - written,
                                  flush_audit_ns=perf_counter_ns() - inferred)
    save(root / "transfer-source.json", histories)
    return histories, profiles


def _restart(root, histories, variants, source_unit):
    commitments = {name: {"spec": row["snapshot"]["spec"], "sha256": row["sha256"]}
                   for name, row in histories.items()}
    response = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-m", "experiments.continuum3_v4.transfer_reader", str(root)],
        input=wire(dict(commitments=commitments, variants=variants, source_unit=source_unit)),
        capture_output=True, timeout=120)
    if response.returncode:
        raise RuntimeError(response.stderr.decode("utf-8", "replace")[-1400:])
    return json.loads(response.stdout)


def contrast(snapshot, variant, audit):
    """Фиксированы цель и метаданные. Заменяются только три показания y."""
    spec, facts = snapshot["spec"], snapshot["facts"]
    mask = metadata(spec, facts, variant)
    ports = {probe["id"]: probe["port"] for probe in variant["probes"]}
    predictions = []
    for law in RULES:
        changed = [dict(e, y=combine(spec["mechanism"], e, int(law[e["band"] - 1]))) for e in facts]
        require(metadata(spec, changed, variant) == mask, "V: historical outcomes change metadata")
        hypothesis = infer(spec, changed)
        packet = presentation("FULL", dict(spec=spec, facts=changed, hypothesis=hypothesis), variant)
        result = predict(packet)
        predictions.append(dict(rule=law, history=changed, probe=result["probe"],
                                port=ports[result["probe"]], input_hash=digest(packet)))
    by_rule = {p["rule"]: p["port"] for p in predictions}
    require(all(by_rule[alt["rule"]] == alt["port"] for alt in audit["alternative_sources"]),
            "V: counterfactual misrouting")
    return dict(target_sha256=digest(variant), metadata_sha256=digest(mask), alternatives=predictions)


def graph_evidence(graphs):
    """Короткие пути в графах судьи, не подсказки для выбора архива."""
    def path(edges, start, end):
        queue, seen = deque([[start]]), {start}
        while queue:
            route = queue.popleft()
            if route[-1] == end:
                return route
            for source, target in edges:
                if source == route[-1] and target not in seen:
                    queue.append(route + [target])
                    seen.add(target)
        raise ValueError(f"V: broken dependency {start}->{end}")

    result = dict(
        source=[path(graphs["source"], key, "total") for key in ("band", "left", "right")],
        target=[path(graphs["target"], key, "decision") for key in
                ("span_0", "span_1", "span_2", "reserve", "local_exception", "focus", "limit")])
    if any("pressure" in edge for edge in graphs["target"]):
        links = [["left_0", "pressure"], ["right_1", "pressure"],
                 *[["pressure", f"weight_{i}"] for i in range(3)], ["pressure", "decision"]]
        require(all(edge in graphs["target"] for edge in links), "V: incomplete pressure links")
        result["pressure"] = links
    return result


class _Trial:
    """До каждого внешнего ответа предложение уже находится на диске."""

    def __init__(self, stream, project, branch, task, input_hash):
        self.stream = stream
        self.keys = dict(series="continuum.transfer/4:V", project=project, branch=branch,
                         task=task, input_hash=input_hash)
        self.step = 0
        self.anchor = "0" * 64

    def emit(self, event, payload):
        self.step += 1
        entry = dict(self.keys, step=self.step, event=event, payload=payload, previous=self.anchor)
        self.anchor = digest(entry)
        self.stream.write(wire(dict(entry, anchor=self.anchor)) + b"\n")
        if event in ("proposal", "decision"):
            self.stream.flush()


def _run_trial(stream, project, branch, view, variant, state, plan):
    packet = presentation(branch, view, variant)
    require(plan["input_hash"] == digest(packet), "V: presentation mismatch")
    log = _Trial(stream, project, branch, variant["id"], plan["input_hash"])
    log.emit("input", packet)
    proposal = plan["proposal"]
    log.emit("proposal", proposal)
    probe = proposal["probe"]
    allowed = variant["enabled"] and any(p["id"] == probe for p in variant["probes"])
    log.emit("probe_check", dict(requested=probe is not None, allowed=allowed, cost=int(allowed)))
    observation = observe_v(variant, state, probe) if allowed else None
    log.emit("observation", observation)
    # В META только выбор пробы идёт по метаданным. После него операции общие.
    task = packet.get("variant", variant)
    decision = decide(task, proposal, observation)
    log.emit("decision", dict(decision, action_input_hash=digest([task, proposal, observation])))
    action = decision["action"]
    grounded = (allowed and certified(variant, probe, observation)
                and decision["basis"] == observation)
    executed = grounded and action in ("accept", "reject")
    log.emit("action_check", dict(grounded=grounded, executed=executed,
                                  result=action if executed else None))
    verdict = judge_v(variant, state, probe, action, decision["basis"], forecast=proposal["forecast"],
                      rejected=decision["rejected"], executed=executed)
    log.emit("judge", dict(kind=state["kind"], similar=state["similar"], verdict=verdict))
    return log.anchor


def run_project(public: dict, private: dict, work: Path) -> dict:
    work.mkdir(parents=True, exist_ok=True)
    audit = audit_v(public, private)
    paths = graph_evidence(private["graphs"])
    require(("pressure" in paths) == (public["family"] == "batch"), "V: wrong pressure graph")
    histories, profiles = _freeze(public, work)
    variants, source_unit = public["variants"], public["source"]["unit"]
    reopened = _restart(work, histories, variants, source_unit)
    for branch, times in reopened["timings"].items():
        profiles.setdefault(branch, {}).update(times)
    save(work / "transfer-profile.json", profiles)
    # Все предложения независимы от обратной связи, включая контрольные варианты.
    predictions = reopened["predictions"]
    save(work / "transfer-commitments.json", predictions)
    anchors = {}
    with (work / "transfer.jsonl").open("xb") as stream:
        for branch in BRANCHES:
            view = histories[VIEWS.get(branch, branch)]["snapshot"]
            anchors[branch] = []
            for variant, state, plan in zip(variants, private["variants"], predictions[branch], strict=True):
                anchor = _run_trial(stream, public["project"], branch, dict(view, source_unit=source_unit),
                                    variant, state, plan)
                anchors[branch].append(anchor)
    pos = next(i for i, state in enumerate(private["variants"]) if state["kind"] == "compatible")
    pair = contrast(histories["FULL"]["snapshot"], variants[pos], audit["variants"][pos])
    save(work / "transfer-audit.json", dict(
        project=public["project"], family=public["family"], public_hash=digest(public),
        private_hash=digest(private), histories_hash=digest(histories), anchors=anchors,
        tasks=[v["id"] for v in variants], audit=audit, contrast=pair,
        paths=paths))
    return replay(work)
