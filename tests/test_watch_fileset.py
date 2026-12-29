"""Состав рабочих файлов входит в основание решения ещё до коммита."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from continuum_next import ConflictError, Store, watch_file
from continuum_next.ledger import canonical
from continuum_next.watch import Watch


def spec(**options):
    return dict(kind="fileset", path="migrations", pattern="*.sql", source="schema", conditions="local") | options


class FilesetWatch(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.directory = self.root / "migrations"
        self.directory.mkdir()
        self.first = self.directory / "001.sql"
        self.second = self.directory / "002.sql"
        self.first.write_bytes(b"CREATE TABLE products(id INT);")
        self.second.write_bytes(b"ALTER TABLE products ADD name TEXT;")

    def watch(self, **options):
        return Watch.preview(self.root, dict(workspace="lab", sources=[spec(**options)]))

    def test_only_approved_selectors(self):
        for pattern in ("", None, "*", "001.sql", "*.s?l", "**/*.sql", r"..\*.sql", "*.*", "*[0-9].sql"):
            with self.subTest(pattern=pattern), self.assertRaises(ValueError):
                self.watch(pattern=pattern)
        for options in (dict(path="../sql"), dict(path=".git"), dict(path=".env"), dict(kind="file"),
                        dict(recursive=True)):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.watch(**options)
        watch = self.watch()
        watch.sources[0]["pattern"] = "*.txt"
        with self.assertRaisesRegex(ValueError, "profile changed"):
            watch.observe()

    def test_identity_binds_address_names_and_bytes_only(self):
        watch = self.watch()
        original, = watch.observe()
        self.assertEqual(original["file_count"], 2)
        self.assertNotIn("001.sql", canonical(original))
        self.assertNotIn("products", canonical(original))
        digest = original["observed"]
        for options in (dict(pattern="00*.sql"), dict(conditions="another")):
            self.assertNotEqual(self.watch(**options).observe()[0]["observed"], digest)
        moved = self.directory.rename(self.root / "archive")
        self.assertEqual(watch.observe()[0]["state"], "unavailable")
        self.assertNotEqual(self.watch(path="archive").observe()[0]["observed"], digest)
        moved.rename(self.directory)
        body = self.first.read_bytes()
        self.first.unlink()
        self.first.write_bytes(body)
        self.assertEqual(watch.observe(), [original])
        before = self.first.stat()
        self.first.write_bytes(body.replace(b"INT", b"BIT"))
        os.utime(self.first, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertNotEqual(watch.observe()[0]["observed"], digest)
        self.first.write_bytes(body)
        self.first.rename(self.directory / "новая.sql")
        self.assertNotEqual(watch.observe()[0]["observed"], digest)

    def test_empty_directory_and_case_sensitive_nonrecursive_pattern(self):
        watch = self.watch(pattern="test_*.spec.ts")
        empty, = watch.observe()
        self.assertEqual((empty["state"], empty["file_count"]), ("measured", 0))
        nested = self.directory / "nested"
        nested.mkdir()
        (nested / "test_new.spec.ts").touch()
        (self.directory / "test_upper.spec.TS").touch()
        (self.directory / "other.spec.ts").touch()
        self.assertEqual(watch.observe(), [empty])
        added = self.directory / "test_new.spec.ts"
        added.touch()
        changed, = watch.observe()
        self.assertNotEqual(changed["observed"], empty["observed"])
        self.assertEqual(changed["file_count"], 1)
        added.unlink()
        self.assertEqual(watch.observe(), [empty])

    def test_limits_and_unsupported_members_never_produce_a_partial_hash(self):
        watch = self.watch()
        size = self.first.stat().st_size + self.second.stat().st_size
        with patch.multiple(watch_file, MAX_ENTRIES=2, MAX_FILES=2, MAX_TOTAL_BYTES=size):
            self.assertEqual(watch.observe()[0]["file_count"], 2)
        for option, value in (("MAX_ENTRIES", 1), ("MAX_FILES", 1), ("MAX_TOTAL_BYTES", size - 1)):
            with self.subTest(option=option), patch.object(watch_file, option, value):
                signal, = watch.observe()
                self.assertEqual(signal["state"], "unavailable")
                self.assertNotIn("observed", signal)
        restricted = self.directory / ".env.sql"
        restricted.touch()
        with patch.object(watch_file, "read_snapshot", side_effect=AssertionError("unexpected read")):
            self.assertEqual(watch.observe()[0]["reason"], "restricted_member")
        restricted.unlink()
        (self.directory / "folder.sql").mkdir()
        self.assertEqual(watch.observe()[0]["reason"], "unsupported_member")

    def test_link_does_not_expand_scope(self):
        outside = self.root / "other.sql"
        outside.write_bytes(b"private")
        link = self.directory / "link.sql"
        link.hardlink_to(outside)
        self.assertEqual(self.watch().observe()[0]["reason"], "unsupported_member")
        if os.name == "posix":
            link.unlink()
            link.symlink_to(outside)
            self.assertEqual(self.watch().observe()[0]["reason"], "unsupported_member")
            (self.root / "redirect").symlink_to(self.directory, target_is_directory=True)
            self.assertEqual(self.watch(path="redirect").observe()[0]["reason"], "directory_redirected")

    def test_changed_during_read_rejects_mixed_snapshot(self):
        watch = self.watch()
        read = watch_file.read_snapshot
        original = self.second.read_bytes()
        self.second.write_bytes(original.replace(b"name", b"cost"))
        changed = False

        def overwrite(path, content):
            before = path.stat()
            path.write_bytes(content)
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))

        def mutate_after_first(path, *args, **kwargs):
            nonlocal changed
            snapshot = read(path, *args, **kwargs)
            if path == self.first and not changed:
                # Ни в один момент оба файла не содержат старый текст.
                overwrite(self.first, snapshot.raw.replace(b"INT", b"BIT"))
                overwrite(self.second, original)
                changed = True
            return snapshot

        with patch.object(watch_file, "read_snapshot", side_effect=mutate_after_first):
            self.assertEqual(watch.observe()[0]["state"], "unavailable")
            self.assertTrue(changed)

        def add_during_read(path, *args, **kwargs):
            (self.directory / "003.sql").touch()
            return read(path, *args, **kwargs)

        with patch.object(watch_file, "read_snapshot", side_effect=add_during_read):
            self.assertEqual(watch.observe()[0]["reason"], "fileset_changed")

    def test_pending_change_blocks_decision_and_rule_before_confirmation(self):
        profile = self.root / "watch.json"
        profile.write_bytes(canonical(dict(workspace="lab", sources=[spec()])).encode())
        store = Store(self.root / "lab.db", actor="writer", watch=profile, strict=True)
        identity = store.scan()["signals"][0]["observed"]
        key = store.create_task("SQL", "Review", "Check", version="v1", complete_basis=True)["id"]
        store.claim_task(key, expected_revision=1)
        entries = [
            dict(kind="claim", id="safe", text="No migration drops a table"),
            dict(kind="evidence", id="review", claim="safe", stance="supports", text="Reviewed scripts",
                 source="schema", conditions="local", **identity),
        ]
        store.finish_task(key, "Checked", expected_revision=2, entries=entries, conclusions=["safe"])
        rule = store.publish_rule("schema.policy", "Keep tables", kind="constraint", scope="database",
                                  reason="Review", source="schema", conditions="local", expected_revision=0,
                                  origin_task=key, origin_evidence="review", **identity)
        baseline = store.audit()

        def check(action):
            target = dict(conditions="local", version="v2")
            options = dict(task_id=key, for_use=True, **target)
            result = store.context(**options)
            self.assertEqual(store.context(full_scan=True, **options), result)
            self.assertEqual(result["matches"][0]["claims"][0]["action"], action)
            self.assertEqual(store.project_rules(**target)["rules"][0]["usable"], action == "use")

        (self.directory / "notes.md").touch()
        check("use")
        with patch.object(watch_file, "MAX_FILES", 1):
            check("recheck")
            self.assertEqual(store.scan()["affected_tasks"], 0)
        added = self.directory / "003.sql"
        added.write_bytes(b"DROP TABLE products;")
        check("recheck")
        plan = store.scan()
        self.assertEqual({row["task_id"] for row in plan["tasks"]}, {key, rule["id"]})
        added.unlink()
        with self.assertRaises(ConflictError):
            store.scan(confirm=plan["digest"])
        check("use")
        self.assertEqual(store.audit(), baseline)
        self.second.unlink()
        check("recheck")
        digest = store.scan()["digest"]
        self.assertEqual(store.scan(confirm=digest)["affected_tasks"], 2)
        self.assertEqual(store.scan(confirm=digest)["status"], "repeated")
        self.assertEqual(store.handoff(key, revision=3)["claims"][0]["state"], "supported")
        self.assertEqual(store.handoff(key)["claims"][0]["state"], "stale")
