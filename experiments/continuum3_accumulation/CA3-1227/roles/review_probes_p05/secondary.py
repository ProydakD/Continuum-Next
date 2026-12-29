"""Один автономный прогон допущенной позиции. Не сохраняет правки и ответ ESLint."""
import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAB = HERE.parents[1]
SECRET = LAB / "private" / HERE.name


def load_module(name, path):
    descriptor = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(descriptor)
    descriptor.loader.exec_module(module)
    return module


p = load_module("_p05_recheck_offline", HERE / "portable.py")


def masked(case, count, positions):
    """Метки кратности и хеш координат сравниваются без публикации примеров."""
    salt = p.encode(case)
    shift = int.from_bytes(bytes.fromhex(p.sha(b"n:" + salt))[:8], "big")
    loc = None if positions is None else p.sha(b"p:" + salt + p.encode(sorted(positions)))
    return dict(mark=shift + count, loc=loc)


def targets(cases):
    return [dict(case=i, tag=c["tag"], **masked(c, c["count"], c.get("positions")))
            for i, c in enumerate(cases, 1)]


def reduced(case, diagnostics):
    flags = set()
    points = [] if "positions" in case else None
    for d in diagnostics:
        if d.get("fatal") or "Definition for rule" in str(d.get("message", "")):
            flags.add("fatal")
        if d.get("ruleId") != case["input"]["rule"]:
            flags.add("foreign")
        if d.get("severity") != 2:
            flags.add("level")
        if not isinstance(d.get("message"), str) or not d["message"].strip():
            flags.add("message")
        if points is not None:
            pos = [d.get("line"), d.get("column")]
            if all(type(x) is int and x > 0 for x in pos):
                points.append(pos)
            else:
                flags.add("malformed")
            if d.get("fix") is not None:
                flags.add("autofix")
    return dict(**masked(case, len(diagnostics), points), flags=[x for x in p.FLAGS if x in flags])


def engine(seal):
    for name in ("bridge.py", "lock.json", "run.cjs", "check.cjs"):
        rel = "roles/bridge_p05/" + name
        p.require(p.sha((LAB / rel).read_bytes()) == seal["lab"][rel], "bridge revision")
    return load_module("_p05_recheck_bridge", LAB / "roles/bridge_p05/bridge.py")


def checked_inputs(reg, bridge):
    body = (SECRET / "packs" / (reg["key_sha"] + ".json")).read_bytes()
    p.require(p.sha(body) == reg["probes"], "changed probes")
    pack = json.loads(body)
    p.require(pack["key_sha"] == reg["key_sha"] and targets(pack["cases"]) == reg["targets"], "targets")
    base = pack["base_key"]
    card, rev, snap = bridge._card(base)
    p.require(snap["sha"] == reg["visible"] and rev == pack["pre_rev"], "wrong tree")
    inputs = [c["input"] for c in pack["cases"]]
    wire = p.encode(dict(major=card["major"], cases=inputs))
    p.require(p.sha(wire) == reg["wire"] and card["runtime"] == reg["runtime"], "wrong transport")
    return base, pack["cases"], inputs


def run(reg, edits, bridge):
    try:
        base, cases, inputs = checked_inputs(reg, bridge)
    except Exception:
        return {"technical": "binding"}
    try:
        replies = bridge.verify_cases(base, edits, inputs)
    except bridge.CandidateError:
        return {"technical": "candidate"}
    except Exception:
        return {"technical": "bridge"}
    try:
        return dict(observed=p.sha(p.encode(replies)),
                    cases=[reduced(c, v) for c, v in zip(cases, replies, strict=True)])
    except Exception:
        return {"technical": "protocol"}


def assess(key, edits):
    """Для оркестратора. Никаких повторов, первичного судьи и подстановок."""
    total = 0
    try:
        key_sha = p.sha(key.encode())
        p.check_sums()
        seal, register = p.register()
        reg = next(r for r in register if r["key_sha"] == key_sha)
        total = len(reg["targets"])
        mask = json.loads((HERE / "mask.json").read_bytes())
        allowed = {k: reg[k] for k in ("step", "slot", "key_sha", "probes")}
        p.require(allowed in mask["selected"], "outside the mask")
        witness = run(reg, edits, engine(seal))
        return p.verdict(reg, "candidate", witness)
    except Exception:
        return p.technical(total, "binding")
