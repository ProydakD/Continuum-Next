"""Одна композиция замороженных классов и отключение каждого компонента на отборе."""
from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from . import contest, metrics, trial
from .protocol import digest, encode, fingerprint, generate, load, require, save, versions

MODES = {"m52": ("Discovery", "Retention"), "without-m31": ("Retention",),
         "without-m92": ("Discovery",), "off": ("Discovery", "Retention")}
REFERENCES = {"without-m31": "m92", "without-m92": "m31", "off": "base"}


def assemble(mode):
    source = ['"""Производный m52: методы m31 и m92, сборка в composition.py."""', "import public"]
    for name, cls in (("m31", "Discovery"), ("m92", "Retention")):
        code = contest.source(name).read_text(encoding="utf-8")
        _, sep, methods = code.partition("class Mechanism(public.Mechanism):")
        require(sep, "component class not found")
        source.append("class " + cls + "(public.Mechanism):" + methods.rstrip())
    source.append(f"class Mechanism({', '.join(MODES[mode])}):\n    pass")
    return ("\n\n\n".join(source) + "\n").encode()


def manifest(original):
    sources = {k: sha256(assemble(k)).hexdigest() for k in MODES}
    require(contest.source("m52").read_bytes() == assemble("m52"), "composition drift")
    return dict(**versions("worker", "executor", "trial", "metrics", "contest", "composition"),
                original=original["plan"], results=digest(original), switches=sources, labels=REFERENCES)


def comparison(rows, originals, baseline):
    summaries, matches = {}, {}
    for mode, group in rows.items():
        stats = metrics.summarize(group)
        sig = [trial.signature(r) for r in group]
        stats.update(signature=digest(sig), source_bytes=len(assemble(mode)))
        summaries[mode] = stats
        if mode in REFERENCES:
            target = originals[REFERENCES[mode]]
            matches[mode] = sum(v == trial.signature(r) for v, r in zip(sig, target, strict=True))
    combo = summaries["m52"]
    combo.update(ablation_ok=all(v == combo["n"] for v in matches.values()),
                 vs_base=metrics.paired(*[[r["own"]["readings"]["C"]["score"]["goal_ok"] for r in group]
                                          for group in (rows["m52"], originals["base"])]))
    combo["excluded"] = contest._gate(combo, baseline)
    return summaries, matches


def execute(folder, command, selection=None):
    selection = selection or folder.parent / "selection"
    original = contest.execute(selection, "audit")
    plan = load(selection / "plan.json")
    require(plan["split"] == "selection", "only pre-final selection permitted")
    if command == "run":
        folder.mkdir(parents=True, exist_ok=False)
        save(folder / "plan.json", manifest(original))
    config = load(folder / "plan.json")
    require(config == manifest(original), "combination plan drift")
    pin = digest(config)
    groups = {k: [] for k in MODES}
    originals = {k: [] for k in REFERENCES.values()}
    with TemporaryDirectory() as work:
        paths = {k: Path(work) / (k + ".py") for k in MODES}
        for mode, path in paths.items():
            path.write_bytes(assemble(mode))
            contest.validate(path)
        for i, spec in enumerate(plan["worlds"]):
            world = generate(spec)
            fixed = load(selection / f"w{i:03}-shared.json.gz")["result"]
            for name in originals:
                originals[name].append(load(selection / f"w{i:03}-{name}.json.gz")["result"])
            for mode, path in paths.items():
                meta = dict(plan=pin, world=i, variant=mode)
                record = folder / f"w{i:03}-{mode}.json.gz"
                result = contest._entry(record, meta, lambda: trial.run(spec, fixed, path, mode != "off"),
                                        command == "audit")
                trial.audit_result(world, spec, result, fixed)
                groups[mode].append(result)
    count = len(plan["worlds"]) * len(MODES)
    require(len(list(folder.glob("w*.json.gz"))) == count, "extra combination record")
    table, matches = comparison(groups, originals, original["summary"]["base"])
    outcome = dict(plan=pin, summary=table, matched=matches, records=count, api_calls=0)
    path = folder / "result.json"
    if not path.exists() and command != "audit":
        save(path, outcome)
    require(encode(load(path)) == encode(outcome), "combination summary drift")
    return outcome


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["run", "resume", "audit"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--selection", type=Path)
    args = parser.parse_args()
    result = execute(**vars(args))
    print(encode({k: v for k, v in result.items() if k != "summary"}))
    for k, v in result["summary"].items():
        print(k, v["pairs"], v["own"]["goals"]["C"], v["path"]["checks"], v["signature"], v.get("excluded", []))
