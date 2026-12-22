"""Оркестратор локальной серии. Нет импорта сетевого транспорта и чтения профиля."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from time import perf_counter_ns

from . import blocks, design, h, readers, stats
from .codec import ROOT, digest, file_hash, load, require, save, wire


def prepare(folder, split, salt, prior=None):
    if prior:
        prior = load(prior)
    plan, inputs = design.plan(split, salt, prior)
    folder.mkdir(parents=True, exist_ok=False)
    save(folder / "prereg.json", design.prereg())
    save(folder / "inputs.json.gz", inputs)
    save(folder / "plan.json", plan)
    save(folder / "pin.json", dict(plan=digest(plan)))
    examples = []
    for family in blocks.FAMILIES:
        example = blocks.gen.block(0, family, 1, canonical=True)
        blocks.verify_block(example)
        examples.append(example)
    save(folder / "examples.json", examples)
    (folder / "records").mkdir()
    return dict(plan=digest(plan), inputs=digest(inputs), projects=len(inputs), split=split)


def inspect(folder):
    plan = load(folder / "plan.json")
    require(load(folder / "pin.json") == {"plan": digest(plan)}, "plan changed")
    require(wire(load(folder / "prereg.json")) == wire(design.prereg()), "code or protocol drift")
    expected, inputs = design.plan(plan["split"], plan["salt"], plan["prior"])
    require(wire(plan) == wire(expected) and wire(load(folder / "inputs.json.gz")) == wire(inputs), "input drift")
    require(wire(load(folder / "examples.json")) == wire(
        [blocks.gen.block(0, family, 1, canonical=True) for family in blocks.FAMILIES]), "example drift")
    return plan, inputs


def check(folder):
    plan, inputs = inspect(folder)
    for spec in inputs:
        for i, world in enumerate(blocks.make_block(spec["block"], 1)):
            for kind in blocks.STRESS:
                alternative = blocks.alternative(blocks.make_block(spec["block"], 1), i, kind,
                                                 spec["block"]["same_number"])
                blocks.verify_world(alternative)
                if kind in ("restore_axis", "restore_reissue"):
                    old = blocks.oracle.value(world["packet"], world["truth"], world["packet"]["target"])
                    new = blocks.oracle.value(alternative["packet"], alternative["truth"], alternative["packet"]["target"])
                    require((old == new) == (kind == "restore_reissue" and spec["block"]["same_number"]),
                            "invalid change pattern")
        for q in spec["history"]["questions"]:
            for n in q["nodes"]:
                blocks.verify_world(n)
    return dict(plan=digest(plan), verified_blocks=len(inputs), graphs=len(inputs)*32,
                finite=blocks.exhaustive(), api_calls=0)


def _path(folder, stage, index):
    return folder / "records" / f"{stage}-{index:02}.json.gz"


def _validated(folder, pin, stage, index):
    path = _path(folder, stage, index)
    record = load(path)
    seal = record.pop("checksum")
    require((record["stage"], record["index"], record["pin"]) == (stage, index, pin)
            and seal == digest(record) and type(record["wall_ns"]) is int and record["wall_ns"] > 0,
            f"record drift: {path.name}")
    return record


def _unit(folder, pin, index, spec, stage, authors, planner):
    cache = ROOT / ".work" / "transfer3" / "checkpoints" / digest([str(folder.resolve()), pin])[:20]
    path = _path(folder, stage, index)
    checkpoint = cache / f"{stage}-{index:02}"
    started = perf_counter_ns()
    if stage == "block":
        data = blocks.run_block(spec["block"], authors, checkpoint)
    elif stage == "reader":
        data = readers.run(spec["reader"])
    else:
        data = h.run(spec["history"], planner, checkpoint_dir=checkpoint)
    ns = perf_counter_ns()-started
    row = dict(stage=stage, index=index, pin=pin, data=data, wall_ns=ns)
    save(path, dict(**row, checksum=digest(row)))
    return dict(stage=stage, index=index, seconds=round(ns/10**9, 3), bytes=path.stat().st_size)


def _analyze(folder, pin, index, spec, authors, planner):
    price = {}
    evidence = {}
    for stage in STAGES:
        rec = _validated(folder, pin, stage, index)
        path = _path(folder, stage, index)
        price[stage] = dict(wall_ns=rec["wall_ns"], bytes=path.stat().st_size, sha256=file_hash(path))
        data = rec["data"]
        if stage == "block":
            blocks.audit_block(spec[stage], authors, data)
            evidence["block"] = stats.block_summary(data)
            evidence["transitions"] = {name: stats.transitions(data, name, "strong")
                                       for name in ("relevant", *authors)}
        elif stage == "reader":
            evidence["reader"] = readers.audit(spec[stage], data)
            evidence["reader_cost"] = {arm: {**v["cost"], "bytes": v["input_bytes"]} for arm, v in data["arms"].items()}
        else:
            require(data["planner"] == planner, "unregistered author")
            evidence["history"] = h.audit(spec[stage], data)
            evidence["history_pairs"] = {}
            for group, a, b in [("shared", "H24", "H0"), ("own", "plan", "none"), ("own", "plan", "note")]:
                def label(row):
                    return "solved" if row["solved"] else "recheck" if row["correct"] else "wrong"
                evidence["history_pairs"][a + "-" + b] = Counter(
                    label(y) + "->" + label(x) for x, y in zip(data[group][a], data[group][b], strict=True))
    return dict(index=index, family=spec["block"]["family"], metrics=price, **evidence)


STAGES = ("block", "reader", "history")


def _inventory(folder, plan):
    paths = {_path(folder, stage, i): (stage, i) for stage in STAGES for i in range(len(plan["inputs"]))}
    actual = set((folder / "records").iterdir())
    require(actual <= paths.keys(), "unexpected trial")
    return paths, actual


def status(folder):
    plan, _ = inspect(folder)
    paths, actual = _inventory(folder, plan)
    pending = [p.name for p in paths if p not in actual]
    return dict(plan=digest(plan), complete=len(actual), assigned=len(paths), pending=pending,
                sealed=(folder / "result.json").exists(), api_calls=0)


def _choice(folder, plan):
    if plan["split"] == "final":
        return dict(chosen=plan["prior"]["choice"], source=plan["prior"]["selection"])
    rows = [_validated(folder, digest(plan), "block", i)["data"] for i in range(len(plan["inputs"]))]
    return stats.selection([stats.block_summary(b) for b in rows], plan["authors"])


def _execute(jobs, fn, args):
    if jobs == 1:
        for values in args:
            yield fn(*values)
    elif args:
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            futures = [pool.submit(fn, *values) for values in args]
            for f in futures:
                yield f.result()


def run(folder, command, stop_after=None, jobs=1):
    require(1 <= jobs <= 4 and (stop_after is None or stop_after > 0), "invalid execution limits")
    plan, inputs = inspect(folder)
    pin = digest(plan)
    paths, actual = _inventory(folder, plan)
    require(command in ("run", "resume") and (command == "resume" or not actual), "use resume, not run")
    if (folder / "result.json").exists():
        return audit(folder, jobs)
    for path in actual:
        _validated(folder, pin, *paths[path])
    remaining = stop_after
    for stage in STAGES:
        choice = _choice(folder, plan) if stage != "block" else None
        if stage == "reader":
            marker = folder / "decision.json"
            if marker.exists():
                require(wire(load(marker)) == wire(choice), "changed selection")
            else:
                save(marker, choice)
        planner = (choice or {}).get("chosen") or "public"
        args = [(folder, pin, i, spec, stage, plan["authors"], planner)
                for i, spec in enumerate(inputs) if _path(folder, stage, i) not in actual]
        if remaining is not None:
            args = args[:remaining]
        for progress in _execute(jobs, _unit, args):
            print(wire(progress), flush=True)
        if remaining is not None:
            remaining -= len(args)
            if remaining == 0:
                return status(folder)
    return audit(folder, jobs, seal=True)


def audit(folder, jobs=1, seal=False):
    require(1 <= jobs <= 4, "invalid audit limits")
    plan, inputs = inspect(folder)
    pin = digest(plan)
    paths, actual = _inventory(folder, plan)
    require(len(paths) == len(actual), "incomplete series")
    decision = _choice(folder, plan)
    require(wire(load(folder / "decision.json")) == wire(decision), "unregistered decision")
    planner = decision["chosen"] or "public"
    args = [(folder, pin, i, spec, plan["authors"], planner) for i, spec in enumerate(inputs)]
    units = list(_execute(jobs, _analyze, args))
    result = dict(pin=pin, decision=decision, units=units, summary=stats.summarize(units, planner))
    path = folder / "result.json"
    if seal:
        save(path, result)
    require(wire(load(path)) == wire(result), "summary drift")
    return dict(plan=pin, sha256=file_hash(path), assigned=len(paths), verified=len(paths),
                planner=planner, api_calls=0)


def clearance(opened, selection, reviews):
    plans = []
    for root in (opened, selection):
        plan, _ = inspect(root)
        plans.append(plan)
    require([p["split"] for p in plans] == ["open", "selection"], "partitions missing")
    require(len(reviews) == 2 and all(path.stat().st_size > 0 for path in reviews), "reviews missing")
    return dict(used=[s for p in plans for s in p["inputs"]], version=digest(design.versions()),
                reviewed={path.parent.name + "/" + path.name: file_hash(path) for path in reviews},
                selection=file_hash(selection / "result.json"),
                choice=load(selection / "result.json")["decision"]["chosen"])
