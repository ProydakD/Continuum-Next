"""Намеренно вредные и полезные синтетические предложения, не результаты моделей."""

import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from .protocol import canonical, digest, prepare, require
from .queue import Queue
from .series import Study, native_path, run
from .test_adviser import fixture, wire, world


def reopened(ticket, chosen):
    with tempfile.TemporaryDirectory(dir=".") as location:
        db = Path(location) / "restart.db"
        provider = ticket["provider"]
        with Queue(db, create=True) as q:
            manifest = q.prepare(dict(provider=provider), [({"case": "restart"}, ticket)])
            q.drain(provider, manifest["plan_sha256"],
                    lambda _: (200, {}, canonical(wire(ticket, key=chosen))))
        with Queue(db) as reader:
            return reader.receipt(digest(ticket))


def replaced_fact():
    return dict(project="project-b", case="one", visible=dict(
        parts=["a", "b"], goal=dict(initial=0, order=["a", "b"]), fault_limit=1, budget=1,
        history=[dict(origin=origin, part=part, bit=bit, active=True)
                 for origin, part, bit in (("x", "a", 1), ("y", "a", 1), ("z", "b", 0))],
        probes=[dict(id="ab", kind="trusted", parts=["a"], origin="new", cost=1),
                dict(id="bb", kind="trusted", parts=["b"], origin="new2", cost=2)]),
        private=dict(bits=dict(a=1, b=1), outcomes=dict(ab=1, bb=1)))


def examples(provider):
    rows = []
    for case in ("changed_route", "misleading_history", "replaced_fact", "withdrawn", "restart",
                 "low_confidence", "same_name_other_scope"):
        source = replaced_fact() if case == "replaced_fact" else world(case != "misleading_history")
        cfg = Study("II" if case == "replaced_fact" else "IV", "dev", "synthetic-only")
        _, _, frame, _ = next(native_path(cfg, source, None))
        ticket, names = prepare(provider, frame.snapshot, frame.candidates)
        chosen = next(alias for alias, key in names.items() if key == 0)
        record = fixture(ticket, key=chosen, confidence=.1 if case == "low_confidence" else .9)
        if case == "restart":
            record = reopened(ticket, chosen)
        receipts = {digest(ticket): record}
        if case == "withdrawn":
            source["visible"]["allowed"] = False
        if case == "same_name_other_scope":
            source["visible"]["scope"] = "tenant-b"
        before = deepcopy(source)
        plain = run(cfg, [source])
        settings = dict(provider=provider, receipt=receipts.get, threshold=.5)
        shadow = run(cfg, [source], mode="shadow", **settings)
        sandbox = run(cfg, [source], mode="sandbox", **settings)
        require(plain["native_sha256"] == shadow["native_sha256"] == sandbox["native_sha256"]
                and before == source, "unexpected_mutation")
        counts = sandbox["counts"]
        rows.append(dict(case=case, native_unchanged=True, native_sha256=plain["native_sha256"],
                         before=counts["native_proved"], sandbox=counts["sandbox_proved"],
                         why=next(k.removeprefix("sandbox_") for k in (
                             "sandbox_unavailable", "sandbox_low_confidence", "sandbox_accepted") if counts.get(k)),
                         shadow=shadow["reasons"] or {"forbidden": 1}))
    return rows


class Counterexamples(unittest.TestCase):
    def test_controlled_outcomes(self):
        for provider in ("decisions", "astra"):
            rows = {r["case"]: r for r in examples(provider)}
            for name in ("changed_route", "replaced_fact", "restart"):
                self.assertEqual((1, 0), (rows[name]["before"], rows[name]["sandbox"]))
            self.assertEqual(0, rows["misleading_history"]["before"])
            self.assertEqual(1, rows["misleading_history"]["sandbox"])
            self.assertEqual(0, rows["withdrawn"]["sandbox"])
            self.assertEqual("low_confidence", rows["low_confidence"]["why"])
            self.assertEqual({"missing_exact_receipt": 1}, rows["same_name_other_scope"]["shadow"])


if __name__ == "__main__":
    print(canonical(dict(synthetic_only=True, paid_requests=0,
                         controls={provider: examples(provider) for provider in ("decisions", "astra")})))
