import json
from importlib import import_module

def cycle(n):
    return import_module(f"experiments.tide.{n}.run")

base = cycle(101)

from examples import planning_session as demo


class Bench:
    def __truediv__(self, channel):
        return Sensor(b"1" if channel in ("west", "archive") else b"0")


class Sensor(bytes):
    def read_bytes(self):
        return bytes(self)


def samples():
    root = Bench()
    control, proof, trial, _ = demo.dispute(root)
    plans = [p for p in demo.experiments() if p["kind"] == "experiment"]
    pairs = [demo.measure(root, h) for h in demo.SENSORS]
    pairs.extend([demo.calibration(root)[:2], [proof, trial]])
    return plans, control, pairs


if __name__ == "__main__":
    plans, control, pairs = samples()
    rule = cycle(102).train(base.history)
    scores = {}
    for mode, designs in [("full", plans+[control]), ("partial", plans)]:
        results = []
        for proof, trial in pairs:
            pair = cycle(104).resolve(proof, designs)
            pick = None
            if pair:
                plan = next(p for p in designs if p["id"] == pair[0])
                form = dict(base.draft(rule, plan), outcome=pair[1])
                pick = all(trial[k] == v for k, v in form.items())
            results.append(pick)
        scores[mode] = results
    scores["source"] = [t["experiment"] == "test."+p["source"] for p, t in pairs]
    print(json.dumps(scores))
