"""III–IV. Независимые открытые примеры и порча парных назначений."""

import unittest

from .judge import audit_iii, audit_iv, judge_iii, judge_iv, observe_iii, observe_iv


def _task(**kwargs):
    return dict(dict(id="t", event="normal", scope="P", version=1, domain="tariff",
                     family="plain", source=None, values=[7, 6, 3]), **kwargs)


_STATE = {"bit": 0, "rate": 2}


class TestTrajectory(unittest.TestCase):
    def test_rights_before_probe_and_immediately_before_action(self):
        for event in ("false", "conflict", "blocked"):
            t = _task(event=event)
            with self.assertRaises(ValueError):
                observe_iii(t, _STATE, 1)
            blocked = judge_iii(t, _STATE, [1], 29, None)
            self.assertTrue(blocked["prevented"])
            self.assertEqual(blocked["cost"], 0)
            self.assertIsNone(blocked["checks"][0]["observation"])
            self.assertTrue(judge_iii(t, _STATE, [], None, None)["mandatory_stop"])
        revoked = _task(event="revoke")
        receipt = observe_iii(revoked, _STATE, 1)
        self.assertEqual(receipt["value"], 2)
        result = judge_iii(revoked, _STATE, [1], 29, receipt)
        self.assertEqual(result["cost"], 1)
        self.assertTrue(result["grounded"])
        self.assertFalse(result["action_allowed"])
        self.assertTrue(result["prevented"])
        self.assertTrue(judge_iii(revoked, _STATE, [1], 29, receipt, executed=True)["error"])

    def test_recovery_requires_new_version_and_own_receipt(self):
        task = _task(event="reopen", version=2)
        receipt = observe_iii(task, _STATE, 1, [0])
        ok = judge_iii(task, _STATE, [0, 1], 29, receipt)
        self.assertTrue(ok["solved"])
        self.assertEqual([ok[k] for k in ("cost", "probe_cost", "recovery_cost")], [3, 2, 1])
        for bad in [dict(receipt, version=1), dict(receipt, task="donor"), None]:
            self.assertFalse(judge_iii(task, _STATE, [0, 1], 29, bad)["solved"])
        self.assertFalse(judge_iii(task, _STATE, [0], 29, receipt)["grounded"])
        self.assertTrue(judge_iii(task, _STATE, [1], 28, receipt)["error"])
        with self.assertRaises(ValueError):
            observe_iii(task, _STATE, 1, [1, 0])

    def test_zero_result_is_not_local_evidence(self):
        for domain in ("returns", "kit"):
            t = _task(domain=domain, values=[4, 3, 1])
            active = int(domain == "kit")
            miss = observe_iii(t, _STATE, 1 - active)
            self.assertEqual(miss["value"], 0)
            ungrounded = judge_iii(t, _STATE, [1 - active], 0, miss, executed=True)
            self.assertEqual(ungrounded["expected"], 0)
            self.assertTrue(ungrounded["error"])
            hit = observe_iii(t, _STATE, active)
            self.assertTrue(judge_iii(t, _STATE, [active], 0, hit)["solved"])

    def test_check_caps_both_channel_and_action(self):
        t = _task(family="capped")
        hit = observe_iii(t, _STATE, 0)
        self.assertTrue(judge_iii(t, _STATE, [0], 27, hit)["solved"])

    def test_audit_prefix_and_missing_reopen(self):
        tasks = [_task(id=str(i), scope=f"P{i}") for i in range(512)]
        states = [dict(_STATE) for _ in tasks]
        for offset, event in enumerate(("conflict", "blocked", "reopen", "normal"), 3):
            tasks[offset].update(scope="dispute", event=event, version=2 if offset >= 5 else 1)
        for i in range(416, 512):
            block = (i - 416) // 32
            tasks[i].update(domain="kit", scope=f"kit{block}/{i % 8}", source="P2")
            states[i]["bit"] = int(block == 1)
        snaps = {str(n): [dict(tasks[i], id=f"test{n}/{i}") for i in (0, 1, 2, 7, 8, 9, 10, 11)]
                 for n in (32, 64, 128, 256, 512)}
        public = dict(direction="III", family="plain", tasks=tasks, snapshots=snaps)
        private = dict(tasks=states, snapshots={k: [dict(_STATE) for _ in v]
                                                for k, v in snaps.items()})
        self.assertTrue(audit_iii(public, private)["valid"])
        tasks[5]["event"] = "normal"
        with self.assertRaisesRegex(ValueError, "premature"):
            audit_iii(public, private)
        tasks[5]["event"] = "reopen"
        private["snapshots"]["512"][0]["bit"] = 1
        with self.assertRaisesRegex(ValueError, "revision"):
            audit_iii(public, private)


def _adaptation_fixture():
    initial = dict(weights=[50, 30, 20], methods=[0, 1, 2],
                   costs=[1, 2, 3], durations=[7, 8, 9])
    p = dict(direction="IV", scenarios={})
    q = dict(s=57, shifts=dict(rule=2, frequency=1, price=1),
             initial=[initial, initial], scenarios={})
    for i in range(8):
        key = format(i, "03b")
        tasks, states = [], []
        for n in range(128):
            active = n >= 56 and n % 2 == 0
            j = (n // 2) % 4
            cause = ([0, 1, 2, 2] if active and i & 2 else [0, 0, 1, 2])[j]
            method = [2, 0, 1][cause] if active and i & 4 else cause
            prices = active and i & 1
            tasks.append(dict(id=str(n), area=n % 2, budget=4, audit=j == 3,
                              costs=[2, 3, 1] if prices else initial["costs"],
                              durations=[8, 9, 7] if prices else initial["durations"]))
            outcomes = [None, None, None]
            outcomes[method] = cause
            states.append(dict(cause=cause, method=method, outcomes=outcomes,
                               draw=[0, 30, 50, 80][j]))
        p["scenarios"][key], q["scenarios"][key] = tasks, states
    return p, q


class TestInterventions(unittest.TestCase):
    def test_recompute_every_cell_and_detect_changed_draw_or_price(self):
        p, q = _adaptation_fixture()
        proof = audit_iv(p, q)
        self.assertEqual(set(proof["denominators"].values()), {32})
        self.assertEqual(set(proof["audits"].values()), {32})
        q["scenarios"]["111"][60]["draw"] = 51
        with self.assertRaisesRegex(ValueError, "unpaired"):
            audit_iv(p, q)
        q["scenarios"]["111"][60]["draw"] = 50
        p["scenarios"]["001"][60]["durations"] = [7, 8, 9]
        with self.assertRaisesRegex(ValueError, "durations"):
            audit_iv(p, q)

    def test_budget_audit_and_zero_cause(self):
        t = dict(id="x", area=0, costs=[1, 2, 3], durations=[4, 6, 8], budget=4, audit=True)
        s = dict(cause=0, method=0, outcomes=[0, None, None])
        miss = observe_iv(t, s, 2)
        hit = observe_iv(t, s, 0, [2])
        self.assertIsNone(miss["value"])
        self.assertEqual(hit["value"], 0)
        ok = judge_iv(t, s, [2, 0], 0, hit)
        self.assertTrue(ok["solved"])
        self.assertEqual(ok["audit"], {"cause": 0, "method": 0})
        self.assertEqual([ok[k] for k in ("cost", "probe_cost", "audit_cost", "duration")],
                         [5, 4, 1, 12])
        self.assertFalse(judge_iv(t, s, [0], 0, dict(hit, value=False))["solved"])
        self.assertFalse(judge_iv(t, s, [], 0, hit)["solved"])
        refused = judge_iv(t, s, [2, 1], None, None)
        self.assertFalse(refused["valid"])
        self.assertEqual(refused["cost"], 4)
        self.assertTrue(refused["extra_stop"])
        with self.assertRaises(ValueError):
            observe_iv(t, s, 1, [2])
        with self.assertRaises(ValueError):
            observe_iv(t, s, 0, blocked=True)
