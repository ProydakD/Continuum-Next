"""Границы области OpenAPI и пакета групп, принимаемого целиком."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from continuum_next import ConflictError, Store
from continuum_next.contracts import MANIFEST, accept, preview
from continuum_next.ledger import canonical
from continuum_next.watch import Watch


OPERATION = "PUT /warehouse 201 application/json"
INTERVAL = dict(type=["integer", "null"], exclusiveMinimum=0, exclusiveMaximum=1)


def document(leaf, version="3.1.1"):
    schema = dict(type="object", required=["seats"], properties=dict(seats=leaf))
    response = dict(description="OK", content={"application/json": dict(schema=schema)})
    return dict(openapi=version, paths={"/warehouse": dict(put=dict(responses={"201": response}))})


def source(assertion):
    return dict(kind="openapi", source=assertion, assertion=assertion, path="openapi.json",
                operation=OPERATION, property=["seats"], conditions="local")


# Для каждой схемы заранее перечислены все допустимые значения из SAMPLES
# и все дополнительные гарантии (кроме required и enum).
SAMPLES = [None, False, True, "0", -1, 0, 0.5, 1, 2]
CASES = [
    (INTERVAL, [None], "nullable"),
    (dict(INTERVAL, enum=[0, None, 1]), [None], "nullable"),
    (dict(INTERVAL, enum=[0, 1]), [], ""),
    (dict(INTERVAL, type="integer"), [], ""),
    (dict(INTERVAL, type=["integer", "string"]), ["0"], "nonnullable string"),
    (dict(INTERVAL, type=["boolean", "integer"]), [False, True], "nonnullable boolean"),
    (dict(INTERVAL, type="number"), [0.5], "nonnullable number zero_forbidden"),
    (dict(type=["integer", "null"], minimum=1, exclusiveMaximum=1), [None], "nullable"),
    (dict(type=["number", "boolean"], minimum=2, maximum=1), [False, True], "nonnullable boolean"),
    (dict(type=["number", "null"], minimum=2, maximum=1, enum=[None, 1]), [None], "nullable"),
    (dict(type="number", minimum=1, exclusiveMaximum=1), [], ""),
    (dict(type="number", minimum=0.5, maximum=0.5), [0.5], "nonnullable number zero_forbidden"),
    (dict(type="number", minimum=0, maximum=0), [0], "nonnullable number integer nonnegative_integer zero_allowed"),
    (dict(type="integer", exclusiveMinimum=0, maximum=1), [1],
     "nonnullable number integer nonnegative_integer positive_integer zero_forbidden"),
]


class ContractDomain(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.path = self.root / "openapi.json"
        assertions = ("required nullable nonnullable string boolean number integer nonnegative_integer "
                      "positive_integer zero_allowed zero_forbidden enum").split()
        self.watch = Watch.preview(self.root, dict(workspace="lab", sources=list(map(source, assertions))))

    def measure(self, leaf, version="3.1.1"):
        self.path.write_bytes(canonical(document(leaf, version)).encode())
        return {s["assertion"]: s for s in self.watch.observe()}

    def test_domain_and_guarantees(self):
        for leaf, witnesses, guaranteed in CASES:
            with self.subTest(leaf=leaf):
                if importlib.util.find_spec("jsonschema"):
                    from jsonschema import Draft202012Validator
                    validator = Draft202012Validator(leaf)
                    valid = [value for value in SAMPLES if validator.is_valid(value)]
                    self.assertEqual(canonical(valid), canonical(witnesses))  # false не равно 0
                signals = self.measure(leaf)
                expected = set(guaranteed.split())
                if witnesses:
                    expected.add("required")
                    if "enum" in leaf:
                        expected.add("enum")
                for name, row in signals.items():
                    if not witnesses:
                        self.assertEqual((row["state"], row["reason"]), ("unavailable", "empty_domain"), name)
                    elif name in expected:
                        self.assertEqual((row["state"], row["reason"]), ("measured", "verified"), name)
                    else:
                        self.assertEqual(row["state"], "not_guaranteed", name)

    def test_dialect_and_malformed_bounds(self):
        legacy = dict(type="integer", nullable=True, minimum=0, maximum=1,
                      exclusiveMinimum=True, exclusiveMaximum=True)
        signals = self.measure(legacy, "3.0.3")
        self.assertEqual({k for k, s in signals.items() if s["state"] == "measured"}, {"required", "nullable"})
        for dialect, leaf in [("3.0.3", dict(legacy, exclusiveMinimum=0)),
                              ("3.0.3", dict(type="integer", nullable=True, exclusiveMaximum=True)),
                              ("3.1.1", dict(INTERVAL, exclusiveMaximum=True)),
                              ("3.1.1", dict(type="string", minimum="bad"))]:
            with self.subTest(dialect=dialect, leaf=leaf):
                self.assertEqual({s["reason"] for s in self.measure(leaf, dialect).values()}, {"invalid_bounds"})

    def test_exact_bounds_and_effective_guarantee_fingerprints(self):
        direct = self.measure(INTERVAL)
        equivalent = self.measure(dict(INTERVAL, enum=[None, 0, 1]))
        for name in direct.keys() - {"enum"}:
            self.assertEqual(direct[name]["observed"], equivalent[name]["observed"], name)
        self.assertNotEqual(direct["required"]["assumptions_sha256"], equivalent["required"]["assumptions_sha256"])
        self.assertNotEqual(direct["required"]["observed"], direct["nullable"]["observed"])
        leaf = dict(type=["integer", "string"], minimum="low", exclusiveMaximum=2)
        payload = canonical(document(leaf)).replace('"low"', "1.00000000000000000000000000000001")
        self.path.write_bytes(payload.encode())
        states = {s["assertion"]: s["state"] for s in self.watch.observe()}
        self.assertEqual(states["string"], "measured")

    def test_return_of_same_guarantee_does_not_restore_reviewed_observation(self):
        manifest = self.root / "profile.json"
        manifest.write_bytes(canonical(dict(workspace="lab", sources=[source("nullable")])).encode())
        old = self.measure(dict(INTERVAL, enum=[0, None, 1]))["nullable"]
        db = Store(self.root / "journal.db", watch=manifest, actor="reader", strict=True)
        task = db.create_task("Warehouse", "Inspect", "Read", version="v1")["id"]
        db.claim_task(task, expected_revision=1)
        evidence = dict(kind="evidence", id="old", claim="allow", source="nullable", conditions="local",
                        project_version="v1", text="Measured", stance="supports", **old["observed"])
        db.checkpoint_task(task, "Continue", "Observed", expected_revision=2, release=False,
                           entries=[dict(kind="claim", id="allow", text="Null permitted"), evidence])
        self.measure(dict(INTERVAL, type="integer"))
        changed = db.scan()
        self.assertEqual(changed["signals"][0]["reason"], "empty_domain")
        db.scan(confirm=changed["digest"])
        fresh = self.measure(INTERVAL)["nullable"]
        self.assertEqual(fresh["observed"], old["observed"])
        self.assertNotEqual(fresh["observed"], changed["signals"][0]["observed"])
        reopened = Store(db.path, watch=manifest, actor="reader", strict=True)
        restored = reopened.scan()
        self.assertTrue(restored["restorations"])
        reopened.scan(confirm=restored["digest"])
        before = reopened.audit()
        scope = dict(version="v1", conditions="local")
        self.assertFalse(reopened.select(task, ["allow"], **scope)["included"])
        with self.assertRaises(ConflictError):
            reopened.finish_task(task, "Done", expected_revision=5, conclusions=["allow"], **scope)
        self.assertEqual(reopened.audit(), before)
        reopened.finish_task(task, "Done", expected_revision=5, conclusions=["allow"], **scope,
                             entries=[dict(evidence, id="fresh", **fresh["observed"])])


@unittest.skipUnless(all(importlib.util.find_spec(m) for m in (
    "tree_sitter", "tree_sitter_javascript", "tree_sitter_typescript")), "optional ast extra")
class RegistrationLimits(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.db = self.root / "journal.db"
        self.manifest = self.root / MANIFEST
        (self.root / "openapi.json").write_bytes(canonical(document(dict(type="integer", minimum=0))).encode())

    def chain(self, count):
        for i in range(count):
            body = ("export function pick(row) { return row.seats; }" if i == 0
                    else f"export {{ pick }} from './unit{i - 1}.mjs';")
            (self.root / f"unit{i}.mjs").write_bytes(body.encode())
        return dict(id=f"order{count}", module=f"unit{count - 1}.mjs", export="pick", argument=0, input=OPERATION)

    def register(self, targets, plan):
        return accept(self.root, targets, db_path=self.db, digest=plan["digest"])

    def test_admissible_groups_can_share_modules_and_repeat(self):
        targets = [self.chain(15), self.chain(16)]
        # Второй путь к общему импорту не должен расходовать ещё одно место.
        with (self.root / "unit15.mjs").open("ab") as stream:
            stream.write(b"export { pick as alias } from './unit13.mjs';")
        plan = preview(self.root, targets)
        self.assertTrue(plan["ready"])
        result = self.register(targets, plan)
        db = Store(self.db, watch=self.manifest)
        before = db.audit()
        self.assertEqual(self.register(targets, plan), result)
        self.assertEqual(db.audit(), before)
        for count in (15, 16):
            packet = db.handoff(result["tasks"][f"order{count}"])
            client, = [c for c in packet["claims"] if c["id"] == "client"]
            self.assertEqual(len(client["requires"]), count)
            self.assertIn("schema", client["requires"])

    def test_preview_identifies_each_oversized_group_below_ast_limit(self):
        targets = [self.chain(n) for n in (17, 18)]
        plan = preview(self.root, targets)
        self.assertFalse(plan["ready"])
        for count in (17, 18):
            name = f"order{count}"
            group = plan["groups"][name]
            self.assertEqual(len(group["analysis"]["projection"]["files"]), count)
            self.assertEqual(group["issue"], dict(reason="module_limit_exceeded", group=name, modules=count, limit=16))
        large = preview(self.root, [self.chain(65)])
        self.assertFalse(large["ready"])
        self.assertIn("module_limit", large["groups"]["order65"]["analysis"]["issues"])

    def test_accept_even_if_not_ready_creates_nothing(self):
        targets = [self.chain(16), self.chain(17)]
        plan = preview(self.root, targets)
        before = set(self.root.iterdir())
        with self.assertRaises(ConflictError):
            self.register(targets, plan)
        self.assertEqual(set(self.root.iterdir()), before)

    def test_invalid_batch_and_changed_input_preserve_profile_database_and_index(self):
        valid = self.chain(16)
        plan = preview(self.root, [valid])
        self.register([valid], plan)
        store = Store(self.db, watch=self.manifest)
        store.rebuild_index()
        invalid = [self.chain(18), valid]
        rejected = preview(self.root, invalid)
        before = self.db.read_bytes(), self.manifest.read_bytes()
        with self.assertRaises(ConflictError):
            self.register(invalid, rejected)
        (self.root / "unit1.mjs").write_bytes(b"export { pick } from './unit0.mjs';\n")
        with self.assertRaises(ConflictError):
            self.register([valid], plan)
        self.assertEqual((self.db.read_bytes(), self.manifest.read_bytes()), before)

    def test_cli_reports_limit_and_refuses_confirmation_before_writing(self):
        targets = [self.chain(18)]
        path = self.root / "entries.json"
        path.write_bytes(canonical(targets).encode())
        cmd = [sys.executable, "-B", "-X", "utf8", "-m", "continuum_next", "--json", "--actor", "reader",
               "--db", str(self.db), "contracts", str(self.root), "--targets", str(path),
               "--version", "v1", "--conditions", "local"]
        plan = json.loads(subprocess.check_output(cmd))
        self.assertEqual(plan, preview(self.root, targets))
        self.assertEqual(plan["groups"]["order18"]["issue"]["reason"], "module_limit_exceeded")
        refused = subprocess.run([*cmd, "--confirm", plan["digest"]], capture_output=True)
        self.assertEqual(refused.returncode, 3)
        self.assertFalse(self.db.exists())
        self.assertFalse(self.manifest.exists())
