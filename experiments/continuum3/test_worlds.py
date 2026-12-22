"""Открытая калибровка; закрытый набор до фиксации протокола не запускается."""
import json
import unittest

from experiments.continuum3.worlds import calibrate, generate, measure, offline, oracle, question, updated, writer


def episode(world, n):
    lab = writer(world, n)
    binding = {key: lab[key] for key in ("source", "version", "environment")}
    for i, sample in enumerate(lab["samples"]):
        sample.update(**binding, ref=f"m{n * 4 + i}")
    request = dict(lab=lab, prior=[], private=None, memory=[])
    plan = offline("plan", request)
    probe, = [p for p in lab["probes"] if p["id"] == plan["probe"]]
    obs = dict(**binding, ref=f"m{n * 4 + 3}", y=measure(world, n, probe["id"]),
               **{k: probe[k] for k in ("x", "z", "flag")})
    published = offline("publish", dict(**request, plan=plan, measurement=obs))
    return lab["samples"] + [obs], plan, published


class Worlds(unittest.TestCase):
    def test_isolation_and_inputs(self):
        for index in range(4):
            world = generate("open", index)
            self.assertEqual(world, json.loads(json.dumps(generate("open", index))))
            task = question(world)
            self.assertEqual(len({tuple(c["values"]) for c in task["choices"]}), 4)
            for n in range(2):
                self.assertEqual(len({c["values"][n] for c in task["choices"]}), 2)
                lab = writer(world, n)
                self.assertEqual(set(lab), {"domain", "source", "version", "environment",
                                            "samples", "probes", "calibration"})
                seen = {(p["flag"], p["z"]) for p in lab["samples"] + lab["probes"] + [lab["calibration"]]}
                self.assertNotIn((task["inputs"][n]["flag"], task["inputs"][n]["z"]), seen)
                with self.assertRaises(ValueError):
                    measure(world, n, "not-an-operation")
                with self.assertRaises(ValueError):
                    writer(world, -1)
            task["choices"][0]["values"].clear()
            self.assertEqual(world, generate("open", index))

    def test_transfer_stale_and_recovery(self):
        for index in range(4):
            world = generate("open", index)
            replacement = updated(world)
            self.assertEqual(question(world, True), question(replacement))
            self.assertEqual(oracle(world, True), "RECHECK")
            self.assertNotEqual(oracle(world), oracle(replacement))
            for current in (world, replacement):
                history, rules = [], []
                for n in range(2):
                    obs, plan, rule = episode(current, n)
                    self.assertNotEqual(plan["prediction"], plan["alternative"])
                    self.assertEqual(rule["forecast"], calibrate(current, n))
                    self.assertEqual(rule["basis"], [r["ref"] for r in obs])
                    history.extend(obs)
                    rules.append(rule)
                payload = dict(task=question(current), history=history, memo="", rules=[])
                self.assertEqual(offline("read", dict(payload, history=[]))["action"], "RECHECK")
                for selected in ([], rules[1:], rules):
                    self.assertEqual(offline("read", dict(payload, rules=selected))["action"], oracle(current))
                corrupted = [dict(rules[0], a1=rules[0]["a1"] + 1), rules[1]]
                self.assertNotEqual(offline("read", dict(payload, rules=corrupted))["action"], oracle(current))
                history[3]["y"] = None
                self.assertEqual(offline("read", payload)["action"], "RECHECK")
                history[3].update(y=obs[-1]["y"], environment="wrong")
                self.assertEqual(offline("read", payload)["action"], "RECHECK")
            old = [episode(world, n) for n in range(2)]
            stale = offline("read", dict(task=question(world, True), history=old[0][0] + old[1][0],
                                         rules=[e[2] for e in old], memo=""))
            self.assertEqual(stale["action"], "RECHECK")
            self.assertEqual(stale["next_source"], old[0][2]["source"])
            self.assertEqual(stale["sources"], [old[1][2]["source"]])
