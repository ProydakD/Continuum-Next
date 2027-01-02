"""Подсказку select повторяем в новом процессе, подставляя только ID."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

import continuum_next
from continuum_next import Store


QUOTES = {"limit": ("scale", "scale reading 17 kg"), "width": ("ruler", "замер: 12 см")}


def quote_command(report, task, claims, evidence):
    """Разобрать единственную команду show для передачи как argv, не через shell."""
    line, = (line for line in report.splitlines() if line.startswith("Цитаты: show "))
    args = shlex.split(line.removeprefix("Цитаты: "))
    if args[:2] != ["show", task]:
        raise ValueError(f"unexpected quote command: {line}")
    ids = {"--claim-ids": claims, "--evidence-ids": evidence}
    command = []
    for i, arg in enumerate(args):
        key, _, value = arg.partition("=")
        if key in ids and value in ("…", "..."):
            first, *rest = ids[key]
            command.extend([f"{key}={first}", *rest])
        elif arg in ("…", "...") and args[i - 1] in ids:
            command.extend(ids[args[i - 1]])
        else:
            command.append(arg)
    return command


class QuoteHint(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.store = Store(self.root / "Журнал измерений.db", actor="tester")
        self.client = [sys.executable, "-B", "-P", "-X", "utf8", "-m", "continuum_next",
                       "--db", str(self.store.path)]

    def record(self, version="v1", conditions="staging"):
        self.task = self.store.create_task("Shipping", "Measure", "Inspect", version=version)["id"]
        self.store.claim_task(self.task, expected_revision=1)
        entries = []
        for claim, (obs, text) in QUOTES.items():
            entries.append(dict(kind="claim", id=claim, text=f"Measured {claim}"))
            entries.append(dict(kind="evidence", id=obs, claim=claim, text=text, source=f"meter.{claim}",
                                stance="supports", conditions=conditions, version="r1", project_version=version))
        self.store.checkpoint_task(self.task, "Review", "Measured", entries=entries, expected_revision=2,
                                   release=False)

    def cli(self, args, status=0):
        package = Path(continuum_next.__file__).resolve().parents[1]
        result = subprocess.run(self.client + args, cwd=self.root, env={**os.environ, "PYTHONPATH": str(package)},
                                stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, status, result.stderr)
        if status:
            self.assertEqual(result.stdout, "")
            return result.stderr
        return result.stdout

    def hint(self, *flags, claims=("limit",)):
        report = self.cli(["select", self.task, *claims, "--page", "first", "--evidence-mode", "refs", *flags])
        for claim in claims:
            obs, text = QUOTES[claim]
            self.assertIn(obs, report)
            self.assertNotIn(text, report)
        return quote_command(report, self.task, claims, [QUOTES[key][0] for key in claims])

    def replay(self, command, claims=("limit",), *, history=False):
        output = self.cli(command)
        options = {arg.partition("=")[0] for arg in command[2:]}
        self.assertTrue({"--at", "--head", "--evidence-ids"} <= options)
        if history:
            self.assertIn("--history", options)
            self.assertIn("история", output)
        else:
            self.assertTrue({"--live", "--snapshot", "--claim-ids"} <= options)
        for claim in claims:
            obs, text = QUOTES[claim]
            self.assertIn(f"{claim} / {obs} · {text}", output.splitlines())

    def test_explicit_joint_target(self):
        self.record()
        self.replay(self.hint("--version", "v1", "--conditions", "staging", "--joint"))

    def test_multiple_ids_and_unicode_target(self):
        version, conditions = "сборка 42", "стенд Ω"
        self.record(version, conditions)
        claims = ("width", "limit")
        self.replay(self.hint("--version", version, "--conditions", conditions, claims=claims), claims)

    def test_plain_select_without_target_or_joint(self):
        self.record()
        self.replay(self.hint())

    def test_implicit_target_is_not_replaced_by_the_joint_pair(self):
        self.record()
        self.replay(self.hint("--joint"))

    def test_watch_hint_expires_when_measurement_changes(self):
        self.record()
        proof = self.root / "requirements.txt"
        proof.write_bytes(b"client==r1\n")
        manifest = self.root / "Локальная сверка.json"
        source = dict(kind="dependency", package="client", path=proof.name, source="meter.limit", conditions="staging")
        manifest.write_text(json.dumps(dict(workspace="lab", sources=[source])), encoding="utf-8")
        self.client.extend(["--watch", str(manifest), "--strict", "--workspace", "lab", "--review-scope", "project"])
        before = self.store.audit()
        command = self.hint("--version", "v1", "--conditions", "staging", "--joint", "--require-origin")
        with self.subTest("fresh"):
            self.replay(command)
        proof.write_bytes(b"client==r2\n")
        error = self.cli(command, status=3)
        self.assertIn("watch", error)
        self.assertNotIn(QUOTES["limit"][1], error)
        self.assertEqual(self.store.audit(), before)

    def test_historical_hint_stays_historical_after_withdrawal(self):
        self.record()
        self.store.checkpoint_task(self.task, "Review", "Withdrawn", expected_revision=3,
                                   entries=[dict(kind="withdraw", target="scale", reason="obsolete")])
        self.replay(self.hint("--at", "3"), history=True)
