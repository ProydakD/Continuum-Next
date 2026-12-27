"""Изолированные крайние случаи без реальных проектов и без чтения скрытых ключей."""
import json
import tempfile
import unittest
from graphlib import CycleError
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock

from src.oracle.capture import capture, validate
from src.oracle.journal import decision, frame, card_and_check, entries_and_files
from src.oracle.release import INPUTS, KEYS, MANIFEST, RAW, release
from src.oracle.snapshots import graph_c, key_b, key_c, wire, values
from src.oracle.verify import index


def sample(*items):
    return {"items": [{"slot": i, "value": v} for i, v in enumerate(items)]}


def fixture():
    return dict(family="local", event="sample", split="dev", role="donor",
                inputs=[dict(call="show", args=[i], kwargs={}) for i in range(4)],
                old_sha="a"*40, new_sha="b"*40, target_index=0, kind="format", summary="Смена вывода")


def scratch():
    base = Path(tempfile.gettempdir()) / "cn3-field-20261227/oracle"
    base.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(dir=base)


class Assumptions(unittest.TestCase):
    def test_bad_assignments(self):
        record = fixture()
        validate([record], "dev")
        for bad in ([record, record], [dict(record, old_sha=record["new_sha"])],
                    [dict(record, target_index=True)], [dict(record, inputs=[])],
                    [dict(record, split="heldout")], []):
            with self.assertRaises(ValueError):
                validate(bad, "dev")
        for ids in (["x", "x"], [], ["y"]):
            with self.assertRaises(ValueError):
                index(ids, lambda x: x, ["x"])

    def test_unstable_repeat_captured_without_key(self):
        provider = Mock()
        x = sample(0, 1, 2, 3)
        provider.observe.side_effect = [x, x, sample(False, 1, 2, 3)]
        with scratch() as folder:
            out = Path(folder)
            with self.assertRaisesRegex(ValueError, "нестабильный"):
                capture(provider, [fixture()], out)
            log = out / "raw/oracle/dev/executions.jsonl"
            lines = [json.loads(row) for row in log.read_text("utf-8").splitlines()]
            self.assertEqual(["ok", "ok", "error"], [r["status"] for r in lines])
            self.assertFalse((out / "corpus").exists())
            with self.assertRaises(FileExistsError):
                capture(provider, [fixture()], out)
            self.assertEqual(provider.observe.call_count, 3)

    def test_release_separates_inputs_and_keys(self):
        with scratch() as folder:
            out = Path(folder) / "bundle"
            vault = Path(folder) / "secret"
            (out / "registration").mkdir(parents=True)
            hashes = []
            for name in sorted(INPUTS | KEYS | RAW):
                path = vault / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(name.encode())
                hashes.append(f"{sha256(name.encode()).hexdigest()}  {name}")
            (out / MANIFEST).write_text("\n".join(hashes), encoding="utf-8")
            self.assertEqual(release(out, vault, "inputs"), 3)
            self.assertTrue(all(not (out / path).exists() for path in KEYS | RAW))
            self.assertEqual(release(out, vault, "inputs"), 3)
            self.assertEqual(release(out, vault, "keys"), 6)
            self.assertEqual(release(out, None, "verify"), 9)
            (out / sorted(INPUTS)[0]).write_bytes(b"X")
            with self.assertRaises(ValueError):
                release(out, vault, "keys")
            with self.assertRaises(FileExistsError):
                release(out, vault, "inputs")
            with self.assertRaises(ValueError):
                release(out, None, "verify")


class ReferenceA(unittest.TestCase):
    def test_both_keys_required_and_basis_can_be_non_unique(self):
        accepted = dict(action="use", reasons=[])
        self.assertEqual(decision(accepted, 4, 4)["basis"], ["T"])
        wrong = decision(accepted, 1, True)
        self.assertEqual((wrong["action"], wrong["basis"], wrong["disagreement"]), ("recheck", ["D"], True))
        for reason, code in [("version_different", "V"), ("proposed", "W"), ("contested", "C"),
                             ("basis_unconfirmed", "F")]:
            refused = dict(action="recheck", reasons=[reason])
            same = decision(refused, 1, 1)
            self.assertEqual((same["action"], same["basis"], same["disagreement"]), ("recheck", [code], True))
            self.assertEqual(decision(refused, True, 1)["basis"], [code, "D"])
        with self.assertRaises(ValueError):
            decision(dict(action="recheck", reasons=[]), 1, 1)

    def test_hidden_decision_not_in_card_or_probe(self):
        record = fixture()
        for i in range(8):
            spec = frame(record, i)
            _, files, watch = entries_and_files(record, spec, "previous")
            store = dict(watch=watch, files=files, claim={"action": "recheck"})
            card, check = card_and_check(record, spec, "previous", "new_value", store, "test", False)
            self.assertEqual(set(card), {"id", "kind", "dependency", "basis", "scope", "claim", "change"})
            self.assertEqual(set(card["basis"]), set("TVFWCD"))
            for forbidden in ("recheck", "use", "new_value", record["new_sha"], record["event"]):
                self.assertNotIn(forbidden, wire([card, check]))
            other = card_and_check(record, spec, "previous", "alternate", store, "test", False)
            self.assertEqual((card, check), other)


class ReferenceB(unittest.TestCase):
    def test_baseline_and_shape_preserving_change(self):
        before = sample("a", "same", True, None)
        identical = key_b(before, before)["clients"]
        self.assertEqual(len(identical), 12)
        self.assertFalse(any(row["changed"] for row in identical.values()))
        changed = key_b(before, sample("A", "same", 1, None))["clients"]
        self.assertEqual({name for name, row in changed.items() if row["changed"]},
                         {"cell0", "cell2", "linked", "walk", "wire", "copy"})
        self.assertTrue(key_b(sample(1.0, "", 2, 3), sample(1, "", 2, 3))["clients"]["cell0"]["changed"])

    def test_change_route_same_result(self):
        answer = key_b(sample("", "a", 3, 5), sample("", "ab", 4, 3))["clients"]
        self.assertTrue(answer["cell1"]["changed"])
        self.assertFalse(answer["route"]["changed"])
        with self.assertRaises(ValueError):
            values({"items": [{"slot": False, "value": "a"}] + sample(1, 2, 3, 4)["items"][1:]})


class ReferenceC(unittest.TestCase):
    def setUp(self):
        x = sample(0, "", False, None)
        self.graph = graph_c(fixture(), x, x)["graph"]
        self.by_id = {n["id"]: n for n in self.graph["nodes"]}
        self.target = next(name for name in self.graph["roots"] if len(self.by_id[name]["requires"]) == 3)

    def test_shared_predecessors_independent_of_order(self):
        self.assertNotIn("action", wire(self.graph))
        answer = key_c(self.graph, self.target)
        probes = self.by_id[self.target]["requires"]
        self.assertEqual(answer["basis"], sorted(["m1", "m2", "s", *probes]))
        self.assertEqual(answer["closure"], sorted([*answer["basis"], self.target]))
        self.assertEqual(answer["action"], "use")
        self.graph["nodes"].reverse()
        self.assertEqual(key_c(self.graph, self.target), answer)
        other = next(k for k in self.by_id if k.startswith("p") and k not in probes)
        self.by_id[other]["revoked"] = True
        self.assertEqual(key_c(self.graph, self.target), answer)
        self.by_id[probes[-1]]["current"] = "different"
        self.assertEqual(key_c(self.graph, self.target)["action"], "recheck")

    def test_incompatible_or_withdrawn_ancestor(self):
        for key, value in [("version", "unknown"), ("scope", "other"), ("revoked", True)]:
            row = self.by_id["s"]
            original = row[key]
            row[key] = value
            self.assertEqual(key_c(self.graph, self.target)["action"], "recheck")
            row[key] = original

    def test_malformed_graph_rejected(self):
        self.graph["nodes"].append(self.by_id["s"])
        with self.assertRaises(ValueError):
            key_c(self.graph, self.target)
        self.graph["nodes"].pop()
        self.by_id["s"]["requires"] = ["missing"]
        with self.assertRaises(ValueError):
            key_c(self.graph, self.target)
        self.by_id["s"]["requires"] = [self.target]
        with self.assertRaises(CycleError):
            key_c(self.graph, self.target)
