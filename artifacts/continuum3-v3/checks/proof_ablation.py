"""Второй принцип P2 при неизменной политике выбора. Только открытые данные."""
from collections import Counter
import importlib
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from experiments.continuum3_v3 import blocks, public
from experiments.continuum3_v3.codec import load, require, wire

sys.modules["public"] = public
solution = importlib.import_module("experiments.continuum3_v3.p2.solution")


def run(world, compact):
    calls = Counter()
    measures = []
    packet = world["packet"]
    history = world["history"]
    with patch.object(public, "evaluate", wraps=public.evaluate) as meter:
        while len(measures) < packet["budget"]:
            plan = solution._choose(packet, history, measures, compact=compact)
            require(blocks.oracle.check_plan(packet, history, measures, plan), "unfounded plan")
            if plan["probe_id"] is None:
                break
            measures.append(blocks.gen.measure(packet, world["truth"], plan["probe_id"]))
        answer = solution._publish(packet, history, measures, compact=compact)
        calls["evaluations"] = meter.call_count
    score = blocks.oracle.assess(packet, history, measures, answer, world["truth"], world["calibration"])
    require(score["data_ok"] and (score["pre"]["correct_answer"] or score["pre"]["correct_refusal"]),
            "wrong publication")
    calls.update(cases=1, probes=len(measures), basis=len(answer["basis"]), answer_bytes=len(wire(answer).encode()),
                 answers=int(score["pre"]["correct_answer"]), refusals=int(score["pre"]["correct_refusal"]))
    return dict(observed=measures, answer=answer, before=plan, cost=dict(calls))


def main():
    specs = load(ROOT / "artifacts/continuum3-v3/open/inputs.json.gz")
    rows = []
    for spec in specs:
        block = blocks.make_block(spec["block"], 1)
        for i in range(4):
            for name in ("eight", "tail"):
                world = blocks.alternative(block, i, name, False)
                a, b = [run(world, compact) for compact in (False, True)]
                require(wire(a["observed"]) == wire(b["observed"]) and
                        wire(a["answer"]) == wire(b["answer"]), "changed measurement or result")
                rows.append(dict(name=name, full=a, compact=b))
    totals = {k: {mode: dict(sum((Counter(r[mode]["cost"]) for r in rows if r["name"] == k), Counter()))
                  for mode in ("full", "compact")} for k in ("eight", "tail")}
    print(wire(dict(totals=totals, cases=rows)))


if __name__ == "__main__":
    main()
