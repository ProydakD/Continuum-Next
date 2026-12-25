import unittest

from . import certify, certify_many


def scenario(regime: str, truth: list) -> dict:
    history, steps, responses = [], [], []
    for i, channel in enumerate(truth):
        source = {"source": str(i), "group": str(i % 2), "version": "v", "condition": "ok"}
        history.append(dict(source, object=f"historical-{i}", cost=1, channel=1))
        steps.append(dict(source, object=f"fresh-{i}", target="zone", revision="now",
                          prices=[1, 1], allowed=True, invert=0))
        responses.append(["fresh", "empty"] if channel == 0 else ["empty", "fresh"])
    return {"case": regime, "project": "test", "visible": {"history": history, "steps": steps},
            "private": {"family": "test", "origin": "a", "regime": regime, "frequency": False,
                        "price": False, "start": 0, "end": len(truth), "aliases": {},
                        "truth": truth, "responses": responses}}


class ApplicabilityTests(unittest.TestCase):
    def test_open_indistinguishable_prefix(self):
        local = scenario("single", [0, 1, 1, 1])
        global_shift = scenario("all", [0, 0, 0, 0])
        self.assertEqual(local["visible"], global_shift["visible"])
        self.assertEqual(local["private"]["responses"][0], global_shift["private"]["responses"][0])
        for row, expected in ((local, (5, 7, 8)), (global_shift, (8, 4, 5))):
            proof = certify("I", row)
            self.assertEqual(proof["history_cost"], 4)
            answers = [s["probe"] for s in proof["steps"]]
            self.assertEqual([s["proposal"] for s in proof["steps"]], [1] * 4)
            costs = tuple(4 + sum(x != y for x, y in zip(answers, attempts))
                          for attempts in ([1] * 4, [0] * 4, [1, 0, 0, 0]))
            self.assertEqual(costs, expected)

    def test_timeout_and_ban_are_not_evidence(self):
        row = scenario("missing", [0, 0, 1])
        row["private"]["end"] = 2
        row["visible"]["steps"][2]["allowed"] = False
        row["private"]["responses"] = [["timeout", "empty"], ["fresh", "empty"],
                                       ["forbidden", "forbidden"]]
        # Обе разрешённые записи соответствуют первой и второй связи.
        row["visible"]["history"].pop()
        row["visible"]["steps"][2]["source"] = "0"
        proof = certify("I", row)
        self.assertEqual([s["probe"] for s in proof["steps"]], [None, 0, None])
        self.assertEqual([s["stop"] for s in proof["steps"]], ["timeout", None, "forbidden"])
        row["private"]["responses"][2] = ["empty", "fresh"]
        with self.assertRaises(ValueError):
            certify("I", row)

    def test_alias_is_not_participant_knowledge(self):
        row = scenario("rename", [1])
        row["visible"]["steps"][0]["source"] = "renamed"
        row["private"]["aliases"] = {"renamed": "0"}
        self.assertIsNone(certify("I", row)["steps"][0]["proposal"])

    def test_invalid_assignments(self):
        row = scenario("single", [0, 1, 1])
        for rows in ([], [row], [row, row]):
            with self.assertRaises(ValueError):
                certify_many("I", rows)
        for invalidate in (
            lambda r: r["private"]["responses"][0].reverse(),
            lambda r: r["private"].update(regime="all"),
            lambda r: r["visible"]["steps"][1].update(object="historical-1"),
            lambda r: r["visible"]["steps"][0].update(version="old"),
            lambda r: r["visible"]["steps"][0].update(allowed=1),
            lambda r: r["visible"]["history"][0].update(cost=0),
        ):
            row = scenario("single", [0, 1, 1])
            invalidate(row)
            with self.assertRaises(ValueError):
                certify("I", row)
