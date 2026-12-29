"""Текстовые основания Python в обычном пути watch, включая повторные чтения."""
from hashlib import sha256
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from continuum_next import ConflictError, Store, python_definition
from continuum_next.ledger import canonical
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project
from continuum_next.watch import Watch, changes
from test_global_memory import bind, git


def spec(symbol="count", **fields):
    return dict(kind="python_definition", symbol=symbol, source=symbol, path="orders.py",
                conditions="local") | fields


class PythonDefinitionWatch(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.path = self.root / "orders.py"
        self.path.write_bytes(b"def count(): return 1\n")

    def watch(self, *sources):
        return Watch.preview(self.root, dict(workspace="lab", sources=list(sources) or [spec()]))

    def test_selectors_are_scoped_to_the_approved_manifest(self):
        for name in ("", "foo()", "class", "f.<locals>.g", "A.B.run", "a..b", "orders:count", "a.3",
                     "count\nmore", "\u212a"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.watch(spec(name))
        for row in (spec(path="../orders.py"), spec(path=".env"), spec(command="run"),
                    spec(kind="file"), spec(symbol=None)):
            with self.subTest(row=row), self.assertRaises(ValueError):
                self.watch(row)
        manifest = self.root / "watch.json"
        manifest.write_bytes(canonical(dict(workspace="lab", sources=[spec()])).encode())
        watch = Watch(manifest)
        manifest.write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "profile changed"):
            watch.observe()

    def test_decorators_multiline_strings_and_last_comment_are_inside_the_span(self):
        source = ('raise RuntimeError("never imported")\n'
                  'class Заказ:\n'
                  '    @(\n'
                  '        wrap(a @ b)\n'
                  '    )\n'
                  '    # owner\n'
                  '    @trace\n'
                  '    async def цена(self):\n'
                  '        return """строка\u2028одна\n'
                  'строка два"""  # итог\n'
                  '    # сосед\n'
                  '    def tax(self): return 2\n')
        self.path.write_bytes(source.encode())
        watch = self.watch(spec("Заказ.цена"))
        first, = watch.observe()
        self.assertEqual((first["state"], first["start_line"], first["end_line"]), ("measured", 3, 10))
        self.assertNotIn("строка", canonical(first))
        for item in ("wrap", "trace", "owner", "одна", "два", "итог"):
            with self.subTest(item=item):
                self.path.write_bytes(source.replace(item, item + "X").encode())
                self.assertNotEqual(first["observed"], watch.observe()[0]["observed"])
        shifted = "# header\n" + source.replace("сосед", "другая строка").replace("return 2", "return 3")
        self.path.write_bytes(shifted.replace("\n", "\r\n").encode("utf-8-sig"))
        signal, = watch.observe()
        self.assertEqual((signal["start_line"], signal["end_line"]), (4, 11))
        self.assertEqual(first["observed"], signal["observed"])
        self.assertNotEqual(first["file_sha256"], signal["file_sha256"])

    def test_address_changes_even_when_method_text_is_identical(self):
        self.path.write_bytes(b"class A:\n    def run(self): pass\nclass B:\n    def run(self): pass\n")
        (self.root / "other.py").write_bytes(self.path.read_bytes())
        rows = [spec("A.run"), spec("B.run"), spec("A.run", path="other.py", source="other"),
                spec("A.run", conditions="other")]
        signals = self.watch(*rows).observe()
        self.assertEqual(len({s["observed"]["sha256"] for s in signals}), 4)
        with patch.object(python_definition, "ALGORITHM", "future"):
            self.assertNotEqual(signals[0]["observed"], self.watch(rows[0]).observe()[0]["observed"])

    def test_only_unique_direct_definitions_qualify(self):
        self.path.write_bytes(b"""
def count(): return 1
if debug:
    def count(): return 2

class Box:
    def quantity(self): return 1
class Box: pass

class Orders:
    @property
    def size(self): return 1
    @size.setter
    def size(self, value): pass
    def get(self):
        def hidden(): pass
        return hidden
""")
        symbols = ["count", "Box.quantity", "Orders.size", "hidden", "Orders.get"]
        rows = self.watch(*(spec(name) for name in symbols)).observe()
        self.assertEqual([r.get("reason") for r in rows],
                         ["definition_ambiguous"] * 3 + ["definition_missing", None])
        self.assertEqual(len(changes(rows)), 1)
        self.assertEqual(rows[-1]["state"], "measured")

    def test_unavailable_never_reuses_previous_definition(self):
        watch = self.watch()
        old, = watch.observe()
        for source in (b"def count(: pass", b"def count(a, a): pass", b"def count(): pass\nreturn 1",
                       b"\xff", b"# coding: latin-1\ndef count(): return 1", b"# coding: unknown-codec\n"):
            with self.subTest(source=source):
                self.path.write_bytes(source)
                signal, = watch.observe()
                self.assertEqual((signal["state"], signal["reason"]), ("unavailable", "invalid_python"))
                self.assertNotIn("observed", signal)
                self.assertFalse(changes([signal]))
        self.path.unlink()
        self.assertEqual(watch.observe()[0]["reason"], "file_unavailable")
        for ending in (b"\n", b"\r", b"\r\n"):
            self.path.write_bytes(ending.join([b"# coding: utf8", b"def count(): return 1"]))
            self.assertEqual(watch.observe()[0]["observed"], old["observed"])
        self.path.write_bytes(b'# header\rdef count(): return "# coding: latin-1"\r')
        self.assertEqual(watch.observe()[0]["state"], "measured")
        with patch.object(python_definition, "MAX_BYTES", 1):
            self.assertEqual(watch.observe()[0]["reason"], "file_too_large")

    def test_single_snapshot_per_module_and_no_cache_by_mtime(self):
        names = [f"item{i}" for i in range(96)]
        raw = "".join(f"def {name}(): return 1\n" for name in names).encode()
        self.path.write_bytes(raw)
        stamp = self.path.stat().st_mtime_ns
        watch = self.watch(*(spec(name) for name in names),
                           dict(source="raw", kind="file", path=self.path.name, conditions="local"))
        first = watch.observe()
        self.assertEqual(watch.stats, dict(physical_reads=1, parses=1, cache_hits=0, fragments=96))
        self.assertEqual(first[-1]["observed"]["sha256"], sha256(raw).hexdigest())
        self.assertEqual(first, watch.observe())
        self.assertEqual(watch.stats, dict(physical_reads=1, parses=0, cache_hits=1, fragments=96))
        self.path.write_bytes(raw.replace(b"return 1", b"return 2", 1))
        os.utime(self.path, ns=(stamp, stamp))
        second = watch.observe()
        self.assertEqual(watch.stats["parses"], 1)
        self.assertEqual({row["file_sha256"] for row in second[:-1]}, {second[-1]["observed"]["sha256"]})
        self.assertEqual([i for i in range(97) if second[i]["observed"] != first[i]["observed"]], [0, 96])

    def test_many_modules_reparse_only_the_changed_file(self):
        sources = []
        for i in range(8):
            path = self.root / f"orders{i}.py"
            path.write_bytes(f"def count(): return {i}\n".encode())
            sources.append(spec(path=path.name, source=f"source{i}"))
        watch = self.watch(*sources)
        watch.observe()
        (self.root / "orders0.py").write_bytes(b"def count(): return 10\n")
        watch.observe()
        self.assertEqual(watch.stats, dict(physical_reads=8, parses=1, cache_hits=7, fragments=8))

    def test_dependency_blocks_behavior_but_keeps_local_text_and_history(self):
        original = b"def rate(): return 1\ndef count(): return rate()\n"
        self.path.write_bytes(original)
        profile = self.root / "watch.json"
        profile.write_bytes(canonical(dict(workspace="lab", sources=[spec(), spec("rate")])).encode())
        store = Store(self.root / "lab.db", actor="reader", watch=profile, strict=True)
        task = store.create_task("Count", "Check", "Read", version="v1", complete_basis=True)["id"]
        store.claim_task(task, expected_revision=1)
        entries = []
        signals = {signal["source"]: signal for signal in store.scan()["signals"]}
        for name, source, requires in (("count", "count", []), ("rate", "rate", []),
                                       ("result", "count", ["count", "rate"])):
            entries.extend([
                dict(kind="claim", id=name, requires=requires, text=f"claim-{name}"),
                dict(kind="evidence", id="proof-" + name, claim=name, text="Observed", stance="supports",
                     source=source, conditions="local", **signals[source]["observed"]),
            ])
        store.finish_task(task, "Done", expected_revision=2, entries=entries, conclusions=["result"])
        initial = store.audit()
        self.path.write_bytes(original.replace(b"return 1", b"return 2"))
        options = dict(task_id=task, for_use=True, conditions="local", version="v2")
        result = store.context(**options)
        self.assertEqual(result, store.context(**options, full_scan=True))
        self.assertEqual({c["id"]: c["action"] for c in result["matches"][0]["claims"]},
                         dict(count="use", rate="recheck", result="recheck"))
        self.assertNotIn("claim-result", canonical(result))
        plan = store.scan()
        self.assertEqual([o["id"] for o in plan["tasks"][0]["observations"]], ["proof-rate"])
        self.path.write_bytes(b"def count(")
        self.assertFalse(store.select(task, ["count"], conditions="local", version="v2")["included"])
        with self.assertRaises(ConflictError):
            store.scan(confirm=plan["digest"])
        self.assertEqual(store.audit(), initial)
        self.path.write_bytes(original.replace(b"return 1", b"return 2"))
        store.scan(confirm=plan["digest"])
        self.assertEqual(store.scan(confirm=plan["digest"])["status"], "repeated")
        self.assertEqual(store.audit()["events"], initial["events"] + 1)
        self.assertTrue(all(c["state"] == "supported" for c in store.handoff(task, revision=3)["claims"]))

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_recall_in_new_commit_and_with_uncommitted_edits(self):
        repo, home = self.root / "repo", self.root / "home"
        repo.mkdir()
        target = repo / self.path.name
        target.write_bytes(self.path.read_bytes())
        git(repo, "init", "-q")
        git(repo, "add", target.name)
        git(repo, "commit", "-qm", "module")
        project = resolve_project(repo, home)
        manifest = canonical(dict(workspace=project.workspace, sources=[spec()])).encode()
        binding = bind(home, project.identity, watch_sha256=sha256(manifest).hexdigest())
        binding.with_suffix(".watch.json").write_bytes(manifest)
        store = ProjectStore(resolve_project(repo, home), strict=True)
        signal, = store.scan(project.workspace)["signals"]
        note = dict(text="count has literal one", observation="return 1", source="count",
                    conditions="local", sha256_hex=signal["observed"]["sha256"])
        saved = store.remember("Count", complete_basis=True, **note)
        partial = store.remember("Partial", **note)

        def actions():
            cards = store.recall("count", conditions="local")["current"]["matches"]
            return {card["task_id"]: card["claims"][0]["action"] for card in cards}

        target.write_bytes(b"def tax(): pass\n" + self.path.read_bytes())
        git(repo, "add", target.name)
        git(repo, "commit", "-qm", "new neighbor")
        self.assertEqual(actions(), {saved["task_id"]: "use", partial["task_id"]: "recheck"})
        target.write_bytes(b"def count(): return 2\n")
        self.assertEqual(set(actions().values()), {"recheck"})
        with self.assertRaises(ConflictError):
            store.remember("Stale", complete_basis=True, **note)
