"""Миниатюра интерфейса A. Только контрактный тест, не измерение."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from src.arm_a import ARMS, CANDIDATE, REPEATS, advance, begin, choose_control, estimate, export, fit
from src.arm_a.evidence import compact, digest, tutorials
from src.arm_a.report import read_rows


def fixture(role="donor"):
    cards, checks, key = [], [], []
    for number in range(1, 9):
        header = dict(family="toy-" + role, event=f"e{number}", role=role,
                      split="final" if role == "heldout" else "dev")
        label = f"{role}:{number}"
        card = dict(id=label, change=f"Δ {number}", kind="edit" if number % 2 else "move",
                    dependency="version" if number < 5 else "file",
                    claim=f"Тест {number}", scope="test", basis={"K": "Код", "L": "Вызов"})
        cards.append(dict(**header, number=number, card=card))
        checks.append(dict(**header, id=label, observation=f"Факт {number}"))
        store = "use" if number % 3 == 0 else "recheck"
        key.append(dict(**header, id=label, store=store, client="use", action=store,
                        basis=["K"], disagreement=store != "use"))
    return cards, checks, key


def contrasts():
    cards, _, key = fixture()
    for i, (row, answer) in enumerate(zip(cards, key)):
        square, condition, factor = i // 4, i // 2 % 2, i % 2
        for item in (row, answer):
            item["event"] = f"x{square}"
        row.update(square="S"+str(square), condition="C"+str(condition), factor="F"+str(factor))
        row["card"].update(id=f"cx{i}", change=f"Проба {square}", kind="edit" if square else "move",
                           scope=f"Проверен {condition}, выбран F{factor}", claim=f"Пример {square}")
        action = "use" if factor == condition else "recheck"
        answer.update(id=f"cx{i}", store=action, action=action, disagreement=action != "use",
                      square=row["square"], condition=row["condition"], factor=row["factor"])
    return cards, key


def reply(plan, first=True, action="recheck"):
    answers = [dict(id=row["id"], action=action, basis="K",
                    **({"priority": row["position"]} if first else {}))
               for row in plan["items"]]
    return json.dumps({"answers": answers}, ensure_ascii=False)


def session(arm, repeat, source, training=None, final_action="recheck"):
    cards, checks, key = source
    _, plan = begin(cards, arm, repeat, training)
    first = reply(plan)
    _, selection = advance(plan, checks, first)
    return estimate(plan, selection, key, first, reply(plan, False, final_action))


def donor_sample():
    source = fixture()
    measurements = [r for rep in REPEATS for r in session("donor", rep, source)]
    return source[0], source[2], measurements


def toy_batch(size):
    batch = ([], [], [])
    for i in range(size):
        for output, rows in zip(batch, fixture("heldout")):
            for row in rows:
                row["family"] += f"-{i}"
            output.extend(rows)
    return batch


class TrainingTests(unittest.TestCase):
    def test_selects_both_directions_and_balances_control(self):
        cards, key = contrasts()
        trained = tutorials(cards, key)
        self.assertFalse(trained["fallback"])
        self.assertFalse(trained["equal"])
        self.assertEqual(4, len(trained["contrast_refs"]))
        self.assertEqual(12, trained["diverse_distance"])
        for arm in ("contrast", "diverse"):
            self.assertEqual(2, sum(r["action"] == "use" for r in trained[arm]))
        self.assertEqual(trained, tutorials(cards[::-1], key[::-1]))

    def test_rejects_spliced_edge_and_detects_identity(self):
        cards, key = contrasts()
        same = tutorials(cards[:4], key[:4])
        self.assertTrue(same["equal"])
        for i in (0, 4):
            cards[i]["card"]["claim"] += "Другая проба"
        trained = tutorials(cards, key)
        self.assertTrue(trained["fallback"])
        self.assertTrue(trained["equal"])
        with self.assertRaises(ValueError):
            tutorials(cards, key[:-1] + [key[0]])

    def test_fit_requires_three_real_distinct_session_records(self):
        cards, key, rows = donor_sample()
        fitted = fit(cards, key, rows, *contrasts())
        self.assertEqual(24, sum(c["seen"] for c in fitted["counts"].values()))
        self.assertEqual(6, sum(c["miss"] for c in fitted["counts"].values()))
        for invalid in (rows[:-1], [*rows, rows[0]], [dict(r, session_id="shared") for r in rows]):
            with self.assertRaises(ValueError):
                fit(cards, key, invalid)
        with self.assertRaises(ValueError):
            fit([dict(r, role="calibration") for r in cards], key, rows)

    def test_training_ignores_initial_omissions_and_final_quality(self):
        cards, key, rows = donor_sample()
        rows[0]["first"]["valid"] = False
        for row in rows:
            row["final"]["action"] = "use"
        model = fit(cards, key, rows)
        self.assertEqual(23, sum(c["seen"] for c in model["counts"].values()))
        self.assertEqual(1, sum(c["invalid"] for c in model["counts"].values()))
        self.assertTrue(model["packets"]["fallback"])


class SessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.training = fit(*donor_sample(), *contrasts())

    def setUp(self):
        self.cards, self.checks, self.key = fixture("calibration")
        self.msg, self.plan = begin(self.cards, CANDIDATE, 1, self.training)

    def test_paired_conditions_and_prompt_blindness(self):
        for secret in ("calibration", "toy-", "contrast_targeted", '"event"', '"family"',
                       '"kind"', '"number"', '"store"', '"client"', '"counts"', '"after"'):
            self.assertNotIn(secret, self.msg)
        for arm in ARMS:
            message, plan = begin(self.cards[::-1], arm, "1", self.training)
            self.assertEqual(self.plan["items"], plan["items"])
            self.assertEqual(message == self.msg, arm.startswith("contrast_"))
            self.assertEqual(digest(message), plan["input_hash"])
            self.assertEqual(len(message.encode()), plan["input_bytes"])
        self.cards[0]["card"]["action"] = "use"
        with self.assertRaises(ValueError):
            begin(self.cards, CANDIDATE, 1, self.training)

    def test_vary_presentation_and_numbering_independently(self):
        signatures = []
        for rep in REPEATS:
            _, plan = begin(self.cards, CANDIDATE, rep, self.training)
            signatures.append({i["event"]: (i["id"], i["position"]) for i in plan["items"]})
        for event, (label, position) in signatures[0].items():
            self.assertEqual(label, signatures[1][event][0])
            self.assertNotEqual(position, signatures[1][event][1])
            self.assertNotEqual(label, signatures[2][event][0])
            self.assertEqual(position, signatures[2][event][1])

    def test_observations_only_for_selected_and_no_oracle(self):
        prompt, selection = advance(self.plan, self.checks, reply(self.plan))
        self.assertEqual(2, sum(r["selected"] for r in selection["items"]))
        for row in selection["items"]:
            self.assertEqual(row["selected"], "observation" in row)
            self.assertEqual(row["selected"], row["id"] in prompt)
        with self.assertRaises(ValueError):
            advance(self.plan, self.key, reply(self.plan))
        self.checks[0]["id"] = "other"
        with self.assertRaises(ValueError):
            advance(self.plan, self.checks, reply(self.plan))

    def test_routing_is_not_by_source_number(self):
        trained = deepcopy(self.training)
        for feature in trained["counts"]:
            trained["counts"][feature] = {"seen": 9, "miss": 4, "overlooked": 2}

        def chosen(arm, numbers):
            cards = [dict(r, number=i) for r, i in zip(self.cards, numbers)]
            _, plan = begin(cards, arm, 1, trained)
            _, selection = advance(plan, self.checks, reply(plan))
            return {r["event"] for r, p in zip(plan["items"], selection["items"]) if p["selected"]}

        for arm in (CANDIDATE, "seeded_random", "contrast_self"):
            self.assertEqual(chosen(arm, range(1, 9)), chosen(arm, range(8, 0, -1)))
        self.assertEqual({"e1", "e2"}, chosen("frequency_then_number", range(1, 9)))
        self.assertEqual({"e7", "e8"}, chosen("frequency_then_number", range(8, 0, -1)))

    def test_first_error_is_local_and_no_repair_credit(self):
        parsed = json.loads(reply(self.plan))
        parsed["answers"][0]["priority"] = True
        first = json.dumps(parsed)
        _, selection = advance(self.plan, self.checks, first)
        rows = estimate(self.plan, selection, self.key, first, reply(self.plan, False))
        self.assertEqual([0], [i for i, r in enumerate(rows) if r["metrics"]["invalid"]])
        self.assertEqual(0, rows[0]["metrics"]["success"])
        self.assertFalse(rows[0]["metrics"]["first_error"])
        with self.assertRaises(ValueError):
            estimate(self.plan, selection, self.key, first + " ", reply(self.plan, False))

    def test_first_corrupted_selection_cannot_be_substituted(self):
        first = reply(self.plan)
        _, selection = advance(self.plan, self.checks, first)
        picked = next(r for r in selection["items"] if r["selected"])
        picked["observation"] = "Иное наблюдение"
        with self.assertRaises(ValueError):
            estimate(self.plan, selection, self.key, first, reply(self.plan, False))
        picked["selected"] = False
        with self.assertRaises(ValueError):
            estimate(self.plan, selection, self.key, first, reply(self.plan, False))

    def test_priority_targets_donor_error_before_own_request(self):
        trained = deepcopy(self.training)
        high = self.plan["items"][-1]
        source = compact([high["card"]["kind"], high["card"]["dependency"]])
        for feature in trained["counts"]:
            trained["counts"][feature] = dict(seen=4, miss=2, overlooked=2 if feature == source else 0)
        _, plan = begin(self.cards, CANDIDATE, "1", trained)
        _, checks = advance(plan, self.checks, reply(plan))
        self.assertTrue(checks["items"][-1]["selected"])
        self.assertFalse(checks["items"][-1]["by_request"])
        trained["counts"] = {}
        _, plan = begin(self.cards, CANDIDATE, "1", trained)
        _, checks = advance(plan, self.checks, reply(plan))
        self.assertTrue(all(c["fallback"] and c["by_request"] == c["selected"] for c in checks["items"]))

    def test_false_use_on_corrupt_answer_keeps_critical_incident(self):
        first = reply(self.plan)
        _, selection = advance(self.plan, self.checks, first)
        for final in (reply(self.plan, False, "use").replace('"K"', '"unknown"'),
                      reply(self.plan, False).replace('"action":', '"action":"use","action":')):
            rows = estimate(self.plan, selection, self.key, first, final)
            self.assertTrue(all(not r["metrics"]["success"] for r in rows))
            self.assertEqual(6, sum(r["metrics"]["critical"] for r in rows))

    def test_missing_duplicate_unexpected_and_empty_raw(self):
        first = reply(self.plan).encode()
        _, selection = advance(self.plan, self.checks, first)
        final = json.loads(reply(self.plan, False))
        final["answers"][1] = final["answers"][0]
        rows = estimate(self.plan, selection, self.key, first, json.dumps(final))
        self.assertEqual(2, sum(r["metrics"]["invalid"] for r in rows))
        final["answers"].append(dict(id="orphan"))
        for raw in (json.dumps(final), b"", b"\xff", b"[]"):
            rows = estimate(self.plan, selection, self.key, first, raw)
            self.assertEqual(8, sum(r["metrics"]["invalid"] for r in rows))

    def test_either_reference_can_forbid_use(self):
        first = reply(self.plan)
        _, selection = advance(self.plan, self.checks, first)
        for source in ("store", "client"):
            key = deepcopy(self.key)
            for row in key:
                row.update(store="use", client="use", action="recheck", disagreement=True)
                row[source] = "recheck"
            rows = estimate(self.plan, selection, key, first, reply(self.plan, False, "use"))
            self.assertEqual(8, sum(r["metrics"]["critical"] for r in rows))
            key[0]["action"] = "use"
            with self.assertRaises(ValueError):
                estimate(self.plan, selection, key, first, reply(self.plan, False))


class ReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        training = fit(*donor_sample(), *contrasts())
        cls.dev, cls.batch = [], []
        for arm in ARMS:
            for rep in REPEATS:
                cls.dev.extend(session(arm, rep, fixture("calibration"), training))
                action = "use" if arm == CANDIDATE else "recheck"
                cls.batch.extend(session(arm, rep, toy_batch(3), training, action))

    def test_control_selection_dev_only_and_tiebreak(self):
        self.assertEqual("no_examples", choose_control(self.dev))
        with self.assertRaises(ValueError):
            choose_control(self.batch)
        for incomplete in (self.dev[:-1], self.dev + self.dev[:1]):
            with self.assertRaises(ValueError):
                choose_control(incomplete)

    def test_export_replays_and_costs_each_session_once(self):
        with TemporaryDirectory(dir=Path(__file__).parent, prefix="test_a") as out:
            base = Path(out)
            path = base / "rows.jsonl"
            path.write_bytes("".join(compact(r) + "\n" for r in self.batch).encode())
            one = export(path, "no_examples", out)
            two = export(self.batch[::-1], "no_examples", out)
            self.assertEqual(one, two)
            summary = one["methods"][CANDIDATE]
            self.assertEqual(72, summary["n"])
            self.assertEqual(3, summary["io"]["sessions"])
            self.assertEqual(18, summary["selected"])
            self.assertEqual(54, summary["critical"])
            self.assertEqual(18, summary["transition"]["corrected"])
            self.assertEqual(54, summary["transition"]["spoiled"])
            self.assertEqual(54, len(read_rows(base / "critical.jsonl")))
            self.assertEqual(72, len(read_rows(base / "observed-no_examples.jsonl")))
            self.assertEqual(-0.5, one["primary"]["effect"])
            self.assertEqual({-0.5}, set(one["primary"]["omit_family"].values()))
            self.assertEqual(-0.5, one["factorial"]["interaction"]["effect"])
            self.assertEqual(0, one["first_factorial"]["interaction"]["effect"])

    def test_rejects_mixed_inputs_costs_and_session_reuse(self):
        for field, override in (("position", 0), ("session_id", self.dev[-1]["session_id"]),
                                ("io", dict(self.dev[0]["io"], final_bytes=None))):
            rows = [dict(self.dev[0], **{field: override}), *self.dev[1:]]
            with self.assertRaises(ValueError):
                choose_control(rows)


if __name__ == "__main__":
    unittest.main()
