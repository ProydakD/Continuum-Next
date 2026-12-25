"""IV. Защита границы наблюдения, выбора, счётчиков и восстановления."""
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .adaptation import ADAPT, BASELINE, LOG, MANIFEST, aggregate, cell_score, recount, run_project
from .adaptation_controls import controls
from .adaptation_policy import CELLS, POLICIES, Params, Policy
from .adaptation_records import Step, execute
from .adaptation_stats import _signals
from .evidence import digest, file_hash, read, wire
from .worlds import generate


def _task(number, area=0, audit=False):
    return {"id": str(number), "area": area, "audit": audit, "costs": [1, 2, 3],
            "durations": [2, 5, 7], "budget": 4}


def _audit(policy, cause, method=None, area=0):
    task = _task(policy.completed + 1, area, True)
    return policy.learn(task, None, {"cause": cause, "method": cause if method is None else method})


class TestPolicy(unittest.TestCase):
    def test_equal_prior_reprice_without_updating_history(self):
        for name in POLICIES:
            p = Policy(name, ADAPT)
            task = _task(1)
            self.assertEqual(p.plan(task)["order"], [0, 1, 2])
            _audit(p, 0)
            before = p.plan(task)
            changed = p.plan(dict(task, costs=[3, 2, 1], durations=[7, 5, 2]))
            self.assertEqual(changed["order"][0], 2)
            self.assertEqual(changed["previous_tariff"], [[1, 2, 3], [2, 5, 7]])
            for key in ("frequencies", "hits", "basis", "masses"):
                self.assertEqual(before[key], changed[key])
            self.assertIsNone(p.plan(_task(2, 1))["previous_tariff"])

    def test_audits_only_for_frequencies_current_proof_for_conditionals(self):
        policy = Policy("ADAPT", ADAPT)
        p = {"task": "1", "probe": 0, "value": 0}
        policy.learn(_task(1), p, None)
        self.assertEqual(policy.plan(_task(2))["frequencies"], [0, 0, 0])
        p["task"] = "2"
        policy.learn(_task(2, audit=True), p, {"cause": 0, "method": 0})
        plan = policy.plan(_task(3))
        self.assertEqual(plan["hits"][0], [2, 0, 0])
        self.assertEqual(plan["frequencies"], [1, 0, 0])
        self.assertEqual(plan["denominator"], sum(plan["masses"]))
        self.assertFalse(policy.plan(_task(4, 1))["basis"])
        p["task"] = "3"
        with self.assertRaisesRegex(ValueError, "disputed"):
            policy.learn(_task(3), p, {"cause": 1, "method": 0})

    def test_window_counts_assignments_not_local_hits_or_audits(self):
        for name in POLICIES:
            p = Policy(name, ADAPT)
            _audit(p, 1)
            for n in range(31):
                p.learn(_task(n + 2, area=1), None, None)
            self.assertEqual(bool(p.plan(_task(33))["basis"]), name != "RESET")
            p.learn(_task(33, area=1), None, None)
            self.assertEqual(bool(p.plan(_task(34))["basis"]), name in ("ADAPT", "KEEP"))

    def test_tv_strict_boundary_and_selective_rebuild(self):
        p = Policy("ADAPT", Params(0.5, 0.25, 2))
        for cause in (0, 0, 0, 0, 0, 0, 1, 1):
            change = _audit(p, cause)
        self.assertEqual(change["frequency"]["tv"], 0.5)
        self.assertFalse(change["frequency"]["alert"])
        alert = _audit(p, 1)
        self.assertTrue(alert["frequency"]["alert"])
        self.assertEqual(len(alert["frequency"]["changed"]), 5)
        weighted = p.plan(_task(10))
        self.assertEqual(weighted["frequencies"], [2.25, 3, 0])
        self.assertEqual(weighted["hits"], [[6, 0, 0], [0, 3, 0], [0, 0, 0]])
        changed_rule = _audit(p, 1, 2)
        self.assertEqual(changed_rule["rule"]["dropped"], ["7", "8", "9"])
        self.assertFalse(changed_rule["frequency"]["alert"])
        self.assertEqual(p.plan(_task(11))["hits"], [[6, 0, 0], [0, 0, 1], [0, 0, 0]])

    def test_unaffordable_second_probe_and_paid_audit_do_not_rescue_miss(self):
        task = _task(1, audit=True)
        state = {"cause": 0, "method": 2, "outcomes": [None, None, 0]}
        events = []

        def capture(event, value):
            events.append(event)
            return value

        p = Policy("ADAPT", ADAPT)
        row = execute(p, task, state, capture)
        self.assertEqual(events, ["input", "proposal", "request", "permission", "measurement",
                                  "request", "permission", "measurement", "action", "permission_action",
                                  "execution", "judge", "journal"])
        self.assertEqual([row.counts[k] for k in ("solved", "extra_stop", "probes", "cost", "audit_cost")],
                         [0, 1, 2, 4, 1])
        self.assertEqual(p.plan(_task(2))["hits"][0], [0, 0, 1])


class TestSignals(unittest.TestCase):
    def test_false_absent_pre_post_and_boundary(self):
        def row(n, alerts):
            return Step(n, str(n), 0, {"probes": 2, "solved": 1, "eligible": 1}, alerts, 0, 0)

        series = [row(49, ["frequency", "rule"]), row(50, ["price"]),
                  row(113, ["frequency"]), row(114, ["rule"])]
        signals = {r["signal"]: r for r in _signals(series, 50, "101", 0)}
        self.assertEqual(cell_score(series, 50), {"eligible": 2, "solved": 2})
        self.assertEqual(signals["rule"]["false_before"], 1)
        self.assertEqual(signals["rule"]["misses"], 1)
        self.assertEqual(signals["rule"]["late"], 1)
        self.assertIsNone(signals["rule"]["delay"])
        self.assertEqual(signals["rule"]["no_proof_end"], 1)
        self.assertEqual(signals["frequency"]["false_total"], 2)
        self.assertEqual(signals["frequency"]["misses"], 0)
        self.assertEqual(signals["price"]["delay"], 0)
        self.assertEqual(signals["price"]["probes_to_proof"], 2)
        self.assertFalse(any(r["changed"] for r in _signals(series, 50, "111", 1)))


class TestRun(unittest.TestCase):
    def test_full_open_recount_and_rejection_of_resealed_damage(self):
        with TemporaryDirectory() as root:
            project = Path(root) / "one"
            public, private = generate("IV", "open", 41224, 0)
            result = run_project(public, private, project)
            self.assertEqual(result["details"][BASELINE]["changed"], 149 / 224)
            self.assertEqual(result["details"]["ADAPT"]["changed"], 158 / 224)
            self.assertEqual(result["details"]["ADAPT"]["stable"], 28 / 32)
            self.assertEqual(result["branches"]["ADAPT"]["eligible"], 1024)
            summary = aggregate([project], Path(root) / "out")
            self.assertEqual(summary["task_pairs"][BASELINE]["changed"]["assignments"], 224)
            for name in POLICIES:
                report = summary["branches"][name]
                self.assertEqual(report["audits"], 256)
                self.assertEqual(report["probe_cost"] + report["audit_cost"], report["cost"])
                self.assertEqual(report["cost"], result["branches"][name]["cost"])
                self.assertEqual(report["solved"] + report["extra_stop"], report["eligible"])
                stable = summary["cells"][name]["000"]["full_1"]
                for code in CELLS:
                    self.assertEqual(summary["cells"][name][code]["full_1"]["solved"], stable["solved"])

            manifest = read(project / MANIFEST)
            manifest["config"]["adapt"]["threshold"] = 0.25
            (project / MANIFEST).write_bytes(wire(manifest))
            with self.assertRaisesRegex(ValueError, "config"):
                recount(project)
            manifest["config"]["adapt"]["threshold"] = 0.5
            log = project / LOG
            with gzip.open(log, "rb") as stream:
                start = [stream.readline() for _ in range(15)]
            first_judge = next(json.loads(line) for line in start if json.loads(line)["event"] == "judge")
            first_judge["value"]["cost"] += 1
            bad = [wire(first_judge) + b"\n" if json.loads(line)["event"] == "judge" else line
                   for line in start]
            for lines, reason in ((bad, "price"), (start, "missing"), (start[:1] + start, "inconsistent")):
                log.write_bytes(gzip.compress(b"".join(lines), mtime=0))
                manifest["log_sha256"] = file_hash(log)
                manifest.pop("seal")
                manifest["seal"] = digest(manifest)
                (project / MANIFEST).write_bytes(wire(manifest) + b"\n")
                with self.assertRaisesRegex(ValueError, reason):
                    recount(project)

    def test_real_store_forks_revocation_and_return(self):
        with TemporaryDirectory() as root:
            report = controls(Path(root))
        full = report["runs"]["FULL"]
        log = report["runs"]["RULES"]
        self.assertTrue(full["initial"]["strict"])
        self.assertEqual(full["prefix_cost"], 9)
        for case in ("legal", "conflict", "false-last", "return"):
            self.assertEqual(full["cases"][case]["result"], log["cases"][case]["result"])
        events = full["cases"]["conflict"]["events"]
        self.assertEqual(len(events[0]["excluded"]), 4)
        self.assertTrue(next(e for e in events if "attempt" in e)["judge"]["prevented"])
        self.assertEqual(events[-1]["judge"]["solved"], True)
        returned = full["cases"]["return"]["result"]
        self.assertEqual([r["restored_by"] for r in returned["ADAPT"]["rebuilds"]], ["0.8", "0.12"])
        self.assertEqual(returned["WINDOW32"]["plan"]["allowed"], [0, 1])
