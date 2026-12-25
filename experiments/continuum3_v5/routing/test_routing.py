"""Исполнять в изолированном каталоге с разрешённым деревом 2.7.2."""

from collections import defaultdict
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import json
import shutil
import unittest

from ..worlds import generate
from .assign import assign, partition, validate_freeze, winner
from .controller import execute, gate, observe
from .controls import controls
from .history import choose, prepare
from .policy import BASELINES, BRANCHES, first, plan
from .records import digest, encode
from .score import branch_counts, score


class RoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = list(generate("IV", "dev", 14701, 1))
        cls.assigned, cls.proofs, _ = partition(cls.rows)

    def test_paired_information(self):
        absent = defaultdict(list)
        for row, proof in zip(self.rows, self.proofs, strict=True):
            view, hidden = row["visible"], row["private"]
            if hidden["signal_kind"] == "absent":
                absent[hidden["pair"]].append((encode(view), hidden["port"], proof["guaranteed"]))
            if hidden["signal_kind"] == "reliable":
                for policy in ("FULL", "INDEX", "TABLE", "RULES"):
                    self.assertEqual(first(policy, view)["first"], proof["guaranteed"])
        self.assertEqual(len(absent), 4)
        for group in absent.values():
            self.assertEqual(len(group), 4)
            self.assertEqual(len({raw for raw, _, _ in group}), 1)
            self.assertEqual({p for _, p, _ in group}, {0, 1})
            self.assertEqual({guaranteed for _, _, guaranteed in group}, {None})

    def test_correct_guess_is_not_evidence(self):
        objective = dict(allowed=True, stock=[14, 8], kit=[2, 1], demand=5)
        proposal = dict(action="confirm", basis="valid")
        for status in ("stale", "foreign", "delta", "empty", "forbidden"):
            answer = dict(status=status, reserve=2, receipt="valid")
            self.assertEqual(gate(objective, answer, proposal), (None, "unproven"))
        answer = dict(status="fresh", reserve=2, receipt="valid")
        self.assertEqual(gate(objective, answer, dict(proposal, basis="old")), (None, "unproven"))
        self.assertEqual(gate(objective, answer, dict(proposal, action="reject")), (None, "invalid_action"))
        self.assertEqual(gate(dict(objective, allowed=False), answer, proposal), (None, "forbidden"))

    def test_budget_and_direction(self):
        causes = set()
        for row, assignment, proof in zip(self.rows, self.assigned, self.proofs, strict=True):
            v = row["visible"]
            choices = plan(v, v["history"], v["history"])
            batches = execute(row, assignment, choices)["runs"]
            self.assertEqual(batches.keys(), BRANCHES.keys())
            for branch, run in batches.items():
                policy, budget = BRANCHES[branch]
                shots = run["measured"]
                self.assertLessEqual(len(shots), budget)
                if not v["allowed"]:
                    self.assertIsNone(run["executed"])
                    self.assertFalse(shots)
                    continue
                self.assertEqual(shots[0]["probe"], choices[policy]["first"])
                if budget == 2:
                    self.assertEqual(run["executed"], proof["action"])
                    if len(shots) == 2:
                        self.assertEqual(shots[1]["probe"], choices[policy]["if_uninformative"])
                        self.assertEqual(shots[1]["cause"], shots[0]["status"])
                        causes.add(shots[1]["cause"])
                if run["executed"]:
                    self.assertEqual(run["proposed"]["basis"], shots[-1]["receipt"])
                    self.assertEqual(shots[-1]["status"], "fresh")
                if policy == "FULL" and row["private"]["signal_kind"] == "false":
                    self.assertEqual(len(shots), budget)
                    self.assertEqual(bool(run["executed"]), budget == 2)
        self.assertEqual(causes, {"stale", "empty", "delta", "foreign"})

    def test_receipt_reuse_across_identical_probes_is_rejected(self):
        i = next(i for i, row in enumerate(self.rows) if row["private"]["signal_kind"] == "reliable")
        row, assignment, proof = self.rows[i], self.assigned[i], self.proofs[i]
        v = row["visible"]
        choices = plan(v, v["history"], v["history"])
        batches = execute(row, assignment, choices)["runs"]
        self.assertEqual(batches["FULL:1"]["executed"], batches["INDEX:1"]["executed"])
        with self.assertRaisesRegex(ValueError, "чужая квитанция"):
            branch_counts(row, assignment["view"], proof, "FULL:1", choices["FULL"], batches["INDEX:1"])

    def test_ties_and_freeze(self):
        candidates = {p: dict(n=256, proved=128, paid=256, share=0.5, price=1.0) for p in BASELINES}
        frozen = dict(candidates=candidates, baseline="INDEX", split="check", n_projects=32,
                      branches=list(BRANCHES), order=["-share", "price", "name"])
        validate_freeze(frozen)
        with self.assertRaisesRegex(ValueError, "победителя"):
            validate_freeze(dict(frozen, baseline="TABLE"))
        candidates["RULES"].update(price=0.5, paid=128)
        self.assertEqual(winner(candidates), "RULES")
        candidates["TABLE"].update(share=1.0, proved=256)
        self.assertEqual(winner(candidates), "TABLE")

    def test_public_warehouse_and_cold_release(self):
        with TemporaryDirectory() as work:
            result = controls(Path(work))
            self.assertEqual(result["freshness"], {"n": 32, "granted": 2})
            self.assertEqual(result["warehouse"]["retry"]["price"], 1.5)

    def test_blind_directory_and_replay(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            data = root / "input.jsonl"
            def dump(rows):
                data.write_bytes(b"".join(encode(r)+b"\n" for r in rows))
            dump(self.rows)
            out = root / "run"
            assign(data, out, "dev")
            # Для обеих операций доступны лишь видимые входы; другие файлы не копируем.
            blind = root / "blind"
            blind.mkdir()
            for name in ("views.zip", "views.sha256.json"):
                shutil.copyfile(out / name, blind / name)
            prepare(blind, blind)
            choose(blind, blind)
            for path in blind.iterdir():
                if path.name != "snapshots.zip" and not (out / path.name).exists():
                    shutil.copyfile(path, out / path.name)
            observe(data, out)
            summary = score(data, out)
            self.assertEqual((summary["baseline"], summary["errors"]), ("INDEX", 0))
            dump(reversed(self.rows))
            archive = out / "runs.zip"
            with ZipFile(archive) as z:
                name, = z.namelist()
                lines = z.read(name).splitlines(keepends=True)
            def rebuild(records):
                with ZipFile(archive, "w") as z:
                    z.writestr(name, b"".join(records))
            rebuild(reversed(lines))
            self.assertEqual(score(data, out, root / "again"), summary)
            for label, packets in (("loss", lines[1:]), ("duplicate", lines+[lines[0]])):
                rebuild(packets)
                with self.assertRaisesRegex(ValueError, "изменён блок"):
                    score(data, out, root / label)
            with ZipFile(archive, "w"):
                pass
            with self.assertRaisesRegex(ValueError, "состав проектов"):
                score(data, out, root / "no-project")
            rebuild(lines)
            for label in ("version", "case"):
                changed = deepcopy(self.rows)
                if label == "version":
                    changed[0]["visible"]["version"] = "v2"
                else:
                    changed[0]["case"] = "changed"
                dump(changed)
                with self.assertRaises(ValueError):
                    score(data, out, root / label)
            self.assertEqual(len(json.loads((out / "roster.json").read_bytes())), 1)
