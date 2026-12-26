"""Публичные контрпримеры и границы доверия. В оценки панелей не входят."""
from hashlib import sha256
import json
import lzma
from pathlib import Path
from tempfile import TemporaryDirectory

from .policy import decide, hypotheses
from .transfer import handoff, put, raw, reopen

CASE = "4269b813b4f6f1e40f8d3fb26c0689f4"
V5 = Path("artifacts/continuum3-v5")


def example(groups=("r", "s")):
    return dict(version="v2", env="prod", facts=["A"], goal="A", budget=0, actions=[],
                runs=[dict(id="x", fact="A", value=1, groups=["r"]),
                      dict(id="y", fact="A", value=1, groups=list(groups))],
                publications=[dict(id="z", parents=["x"], text="1")])


def parity():
    v = example(["s"])
    v["runs"] += [dict(id="b1", fact="B", value=1, groups=["p"]),
                  dict(id="b2", fact="B", value=1, groups=["p", "q"])]
    v.update(facts=["A", "B"], goal=["xor", "A", "B"], budget=2,
             actions=[dict(id=f, kind="measure", cost=2, fact=f) for f in ("A", "B")])
    return v


def freshness(rows, at):
    active = [r for r in rows if r["rev"] <= at and (not r["withdrawn"] or r["withdrawn"] > at)]
    if any(r["event"]["key"] == "ban" for r in active):
        return []
    cutoff = max((r["withdrawn"] for r in rows if r["event"]["key"] == "ban"
                  and r["withdrawn"] and r["withdrawn"] <= at), default=0)
    return [r["event"]["id"] for r in active if r["rev"] > cutoff
            and r["event"]["version"] == "v2" and r["event"]["conditions"] == "prod"
            and r["event"]["source"] == "instrument"
            and r["event"]["payload"]["parent"] == r["event"]["id"]]


def lifetime(db, engine, wheel):
    def reading(tag, version="v2", env="prod", parent=None):
        return put(tag, "reading", dict(parent=parent or tag, bit=1), version, env, "instrument")
    events = [reading("old"), put("ban", "ban", True, "v2", "prod"),
              dict(op="withdraw", id="revoke", target="old", reason="expired"),
              reading("during"), dict(op="withdraw", id="lift", target="ban", reason="enabled"),
              reading("copy", parent="old"), reading("elsewhere", env="test"),
              reading("stale", version="v1"), reading("fresh")]
    rows, _ = reopen(engine, db, wheel, events, retry_id=True)
    states = [freshness(rows, rev) for rev in range(1, len(events)+1)]
    if states != [["old"], [], [], [], [], [], [], [], ["fresh"]]:
        raise RuntimeError("stale trust after reopen")
    return dict(events=events, eligible=states, retry="repeated", altered_id="ValueError",
                spent_ids=[r["event"]["id"] for r in rows if r["withdrawn"]])


def historic():
    # Из Transfer5 доступны точная запись результата и изменённый фрагмент, не закрытый весь вход.
    from ...continuum3_v5.false_evidence.policy import Model
    info = json.loads((V5 / "roles/counterexamples/results/cover.json").read_bytes())["examples"]["hidden/PROV/error"]
    archive = V5 / "runs/II/events-002.jsonl.xz"
    with lzma.open(archive) as stream:
        event = next(json.loads(line) for line in stream if CASE.encode() in line and b'"arm":"PROV"' in line)
    if (event["case"], event["trial"]) != (info["case"], info["trial"]):
        raise ValueError("historical assignment mismatch")
    changed, = info["changed"]
    fact = changed["part"]
    recorded, actual = changed["recorded"][0], changed["actual"]
    # Свернуть остальные правильные поля XOR в один инвариантный бит.
    offset = event["accepted"] ^ recorded
    old = dict(parts=[fact], budget=1, fault_limit=1, goal=dict(initial=offset, order=[fact]),
               probes=[], history=[dict(id=str(i), part=fact, origin=origin, bit=bit, active=True)
                                   for i, (origin, bit) in enumerate(zip(changed["apparent"], changed["recorded"]))])
    replay = Model(old).answer("PROV", None, None)
    if replay["accepted"] != event["accepted"] or offset ^ actual != event["truth"]:
        raise RuntimeError("historical fragment")
    v = example()
    v["facts"] = [fact, "offset"]
    v["goal"] = ["xor", fact, "offset"]
    for row, origin in zip(v["runs"], changed["apparent"]):
        row.update(id=origin, fact=fact, value=recorded)
    v["runs"] += [dict(id=g, fact="offset", value=offset, groups=[g]) for g in ("u", "v")]
    v["publications"] = []
    restored = decide("TRACE", v, [])
    if restored["decision"] is not None or restored["alternatives"] != [0, 1]:
        raise RuntimeError("unsafe replay")
    return dict(archive_sha=sha256(archive.read_bytes()).hexdigest(), event=event, changed=changed,
                replay="reduced_xor", old=old, PROV=replay, visible=v, TRACE=restored,
                first_difference="no probe: distinct labels are not evidence of independence")


def stress():
    independent = example(["s"])
    identical = decide("TRACE", independent, [])
    duplicate = example()
    duplicate["publications"].extend(dict(id=f"copy{i}", parents=["z"], text="1") for i in range(1000))
    flood = decide("TRACE", duplicate, [])
    registry = example()
    registry.update(budget=1, actions=[dict(kind="link", id="certify", run="y", cost=1)])
    question = decide("TRACE", registry, [])
    if question["action"]["id"] != "certify":
        raise RuntimeError("link was not requested")
    false = decide("TRACE", registry, [dict(id="certify", reply="s")])
    if identical["decision"] != 1 or flood["decision"] is not None or false["decision"] != 1:
        raise RuntimeError("stress controls")
    return dict(false_merge=dict(visible=registry, independent_receipt="s",
                                 MERGE=decide("MERGE", registry, [])["decision"],
                                 TRACE=false["decision"]),
                false_similarity=dict(visible=independent, decision=identical["decision"],
                                      merged_would_stop=decide("TRACE", example(["r"]), [])["decision"]),
                two_faults=dict(observed=independent, faults=["r", "s"], actual=0,
                                wrong_admission=identical["decision"]),
                dishonest_registry=dict(visible=registry, actual_group="r", reported="s", actual=0,
                                        wrong_admission=false["decision"]),
                duplication=dict(added=1000, decision=flood["decision"]))


def run(out, wheel):
    stages = {}
    with TemporaryDirectory(dir=out) as folder:
        for engine in ("FULL", "SQL"):
            stem = Path(folder)
            images = [raw(v) for v in [example(), example(["s"]), example(["r"]), parity()]]
            restored, _ = handoff(engine, stem / engine, wheel, images)
            unknown, distinct, shared, xor = map(json.loads, restored)
            plans = [decide("TRACE", v, []) for v in (unknown, distinct, shared, xor)]
            outcomes = {(fact + str(bit)): decide("TRACE", xor, [dict(id=fact, reply=bit)])["alternatives"]
                        for fact, bit in (("A", 1), ("B", 0), ("B", 1))}
            if ([p["decision"] for p in plans[:3]] != [None, 1, None] or plans[0]["worlds"] != 3
                    or plans[3]["action"]["id"] != "B" or outcomes != {"A1": [0, 1], "B0": [1], "B1": [0]}):
                raise RuntimeError("open example")
            stages[engine] = dict(plans=plans, xor=outcomes, worlds=[w._asdict() for w in hypotheses(unknown)],
                                  lifetime=lifetime(stem / ("epoch"+engine), engine, wheel))
    if stages["FULL"] != stages["SQL"]:
        raise RuntimeError("control transfer")
    return dict(stages=stages, historic=historic(), stress=stress())
