import json
import os
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from continuum_next import ConflictError, Store, openapi
from continuum_next.ledger import canonical
from continuum_next.watch import Watch, changes


OPERATION = "PATCH /cargo/{id} 201 application/vnd.stock+json"


def spec(source="units", assertion="nonnegative_integer", *, leaf="units", **options):
    return dict(kind="openapi", path="cargo.json", operation=OPERATION, source=source,
                conditions="lab", property=["result", "row", leaf], assertion=assertion) | options


def ref(name):
    return {"$ref": "#/components/schemas/" + name}


def obj(**properties):
    return dict(type="object", required=list(properties), properties=properties)


class OpenAPITests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.path = self.root / "cargo.json"
        self.manifest = self.root / "watch.json"
        self.scalar = dict(type="integer", minimum=0, description="Count")
        self.row = obj(units=ref("Alias"), fee=ref("Alias"), tax=ref("Count"), other=dict(type="integer", minimum=0))
        self.schemas = dict(Payload=obj(result=obj(row=ref("Row"))), Row=self.row,
                            Alias=ref("Count"), Count=self.scalar)
        response = dict(description="OK", content={"application/vnd.stock+json": dict(schema=ref("Payload"))})
        action = dict(responses={"201": {"$ref": "#/components/responses/Created"}})
        self.api = dict(openapi="3.1.0", info=dict(title="Cargo", version="1"),
                        paths={"/cargo/{id}": dict(patch=action)},
                        components=dict(schemas=self.schemas, responses=dict(Created=response)))
        self.write()

    def write(self, **kwargs):
        self.path.write_bytes(json.dumps(self.api, **kwargs).encode())

    def watch(self, *sources):
        self.manifest.write_bytes(canonical(dict(workspace="lab", sources=list(sources) or [spec()])).encode())
        return Watch(self.manifest)

    def test_exact_address_does_not_fall_back_to_another_successful_response(self):
        variants = [("/cargo/{id}", "/cargo", "route_missing"), ("PATCH", "GET", "method_missing"),
                    ("201", "200", "status_missing"), ("vnd.stock+json", "json", "media_missing")]
        for old, new, reason in variants:
            with self.subTest(reason=reason):
                signal, = self.watch(spec(operation=OPERATION.replace(old, new))).observe()
                self.assertEqual((signal["state"], signal["reason"], signal["boundary"]),
                                 ("unavailable", reason, "operation"))
        path = self.api["paths"]["/cargo/{id}"]
        self.api["components"]["pathItems"] = {"Cargo": path}
        self.api["paths"]["/cargo/{id}"] = {"$ref": "#/components/pathItems/Cargo"}
        self.write()
        self.assertEqual(self.watch().observe()[0]["state"], "measured")

    def test_ancestor_must_be_an_available_required_nonnullable_object(self):
        watch = self.watch()
        payload = self.schemas["Payload"]
        for override, reason in [(dict(type=["object", "null"]), "object_not_guaranteed"),
                                 (dict(required=[]), "property_optional"),
                                 (dict(required=["result", "result"]), "invalid_required"),
                                 (dict(required="result"), "invalid_required"),
                                 (dict(properties={}), "property_missing"),
                                 (dict(anyOf=[]), "unsupported_object")]:
            with self.subTest(reason=reason):
                self.schemas["Payload"] = payload | override
                self.write()
                signal, = watch.observe()
                self.assertEqual((signal["reason"], signal["depth"]), (reason, 0))
                self.assertNotEqual(signal["state"], "measured")

    def test_literal_keys_transitive_shared_references_and_local_failure_boundary(self):
        name = "net.units/one~two"
        self.row["required"].append(name)
        self.row["properties"][name] = dict(type="integer", minimum=12)
        self.write()
        watch = self.watch(*(spec(field, leaf=field) for field in ("units", "fee", "tax", name)))
        previous = watch.observe()
        self.assertEqual({signal["state"] for signal in previous}, {"measured"})
        self.assertEqual(previous[0]["reference_count"], 5)
        self.scalar["minimum"] = -1
        self.write()
        current = watch.observe()
        self.assertEqual([signal["reason"] for signal in current], ["negative_possible"] * 3 + ["verified"])
        self.assertEqual(current[-1]["observed"], previous[-1]["observed"])
        self.schemas["Alias"] = ref("Absent")
        self.scalar["minimum"] = 0
        self.write()
        current = watch.observe()
        self.assertEqual([signal["reason"] for signal in current], ["reference_missing"] * 2 + ["verified"] * 2)
        self.assertEqual((current[0]["boundary"], current[0]["depth"]), ("fragment", 3))
        self.assertTrue(changes(current)[0]["target_only"])
        self.assertNotIn("target_only", changes(current)[-1])

    def test_guarantee_is_not_the_file_the_domain_or_a_sibling_assertion(self):
        watch = self.watch(spec(), spec("zero", "zero_allowed"), spec("nonzero", "zero_forbidden"),
                           spec("pos", "positive_integer"), spec("other", conditions="other"))
        old = watch.observe()
        self.assertEqual(len({s["fragment"] for s in old}), 1)
        self.assertEqual(len({s["observed"]["sha256"] for s in old}), 5)
        self.assertEqual([s["reason"] for s in old], ["verified"] * 2 + ["zero_possible"] * 2 + ["verified"])
        self.scalar["minimum"] = 1
        self.write()
        new = watch.observe()
        self.assertNotEqual(old[0]["file_sha256"], new[0]["file_sha256"])
        self.assertNotEqual(old[0]["assumptions_sha256"], new[0]["assumptions_sha256"])
        self.assertEqual(old[0]["observed"], new[0]["observed"])
        self.assertEqual([s["reason"] for s in new], ["verified", "zero_excluded"] + ["verified"] * 3)
        self.assertNotEqual(old[1]["observed"], new[1]["observed"])

    def test_exact_numeric_bounds_and_empty_domains(self):
        watch = self.watch(spec(), spec("zero", "zero_allowed"))
        for bounds, outcome, zero in [
                (dict(minimum=-1), "negative_possible", "verified"),
                (dict(exclusiveMinimum=-1), "verified", "verified"),
                (dict(minimum=-0.9, maximum=0.3), "verified", "verified"),
                (dict(minimum=0, exclusiveMinimum=0), "verified", "zero_excluded"),
                (dict(minimum=0, exclusiveMinimum=-3), "verified", "verified"),
                (dict(maximum=-1), "negative_possible", "zero_excluded"),
                (dict(exclusiveMaximum=0), "negative_possible", "zero_excluded"),
                (dict(minimum=0.1, maximum=0.9), "empty_domain", "empty_domain"),
                (dict(minimum=0, exclusiveMaximum=0), "empty_domain", "empty_domain"),
                (dict(minimum=False), "invalid_bounds", "invalid_bounds"),
                (dict(exclusiveMinimum=True), "invalid_bounds", "invalid_bounds")]:
            with self.subTest(bounds=bounds):
                self.schemas["Count"] = dict(type="integer", **bounds)
                self.write()
                self.assertEqual([row["reason"] for row in watch.observe()], [outcome, zero])
        self.schemas["Count"] = dict(type="integer", minimum="exact")
        self.write()
        self.path.write_bytes(self.path.read_bytes().replace(b'"exact"', b"-0.99999999999999999999"))
        self.assertEqual(watch.observe()[0]["state"], "measured")

    def test_effective_enum_is_a_set_not_an_example(self):
        watch = self.watch(spec(), spec("enum", "enum"), spec("zero", "zero_allowed"))
        self.schemas["Count"] = dict(type=["integer", "null"], enum=[1, 0, 3])
        self.write()
        old = watch.observe()
        self.assertEqual([s["state"] for s in old], ["measured"] * 3)
        for values in ([3.0, 0, 1], [1, 0, 3, True]):
            self.schemas["Count"]["enum"] = values
            self.write()
            self.assertEqual([r["observed"] for r in old], [r["observed"] for r in watch.observe()])
        self.schemas["Count"] = dict(enum=[2, 8])
        self.write()
        new = watch.observe()
        self.assertEqual(old[0]["observed"], new[0]["observed"])
        self.assertNotEqual(old[1]["observed"], new[1]["observed"])
        self.assertEqual(new[2]["reason"], "zero_excluded")
        for schema, reason in [(dict(enum=[1, 2, -1]), "negative_possible"),
                               (dict(enum=[1, 2, None]), "nullable"),
                               (dict(enum=[True, 1]), "type_not_guaranteed"),
                               (dict(enum=[0.1, 1]), "type_not_guaranteed"),
                               (dict(type="integer", minimum=0, enum=[-3]), "empty_domain"),
                               (dict(enum=[1, 1.0]), "invalid_enum"),
                               (dict(enum=[["a", "b"]]), "unsupported_enum"),
                               (dict(type="integer", example=10), "negative_possible")]:
            with self.subTest(schema=schema):
                self.schemas["Count"] = schema
                self.write()
                self.assertEqual(watch.observe()[0]["reason"], reason)

    def test_nullable_is_versioned_and_required_is_independent_of_null(self):
        watch = self.watch(spec(), spec("null", "nullable"), spec("exists", "required"))
        for version, schema, reasons in [
                ("3.0.3", dict(type="integer", minimum=0, nullable=True), ["nullable", "verified", "verified"]),
                ("3.0.3", dict(type="integer", minimum=0, exclusiveMinimum=True),
                 ["verified", "nullability_mismatch", "verified"]),
                ("3.0.3", dict(type=["integer", "null"], minimum=0), ["invalid_or_missing_type"] * 3),
                ("3.1.1", dict(type=["null", "integer"], minimum=0), ["nullable", "verified", "verified"]),
                ("3.1.1", dict(type="integer", minimum=0, nullable=True), ["invalid_nullable"] * 3),
                ("2.0", dict(type="integer", minimum=0), ["unsupported_openapi"] * 3)]:
            with self.subTest(version=version, schema=schema):
                self.api["openapi"] = version
                self.schemas["Count"] = schema
                self.write()
                self.assertEqual([s["reason"] for s in watch.observe()], reasons)

    def test_scalar_assertions_do_not_coerce_strings_booleans_or_real_values(self):
        names = ("integer", "number", "string", "boolean", "nonnullable", "nullable")
        watch = self.watch(*(spec(name, name) for name in names))
        for node, expected in [(dict(type="number"), {"number", "nonnullable"}),
                               (dict(type="integer"), {"number", "integer", "nonnullable"}),
                               (dict(type="number", enum=[1.0, 7]), {"number", "integer", "nonnullable"}),
                               (dict(type="number", enum=[0.1, 7]), {"number", "nonnullable"}),
                               (dict(type="string", enum=["0"]), {"string", "nonnullable"}),
                               (dict(type="boolean"), {"boolean", "nonnullable"}),
                               (dict(type=["integer", "null"]), {"nullable"})]:
            with self.subTest(node=node):
                self.schemas["Count"] = node
                self.write()
                self.assertEqual({s["assertion"] for s in watch.observe() if s["state"] == "measured"}, expected)

    def test_raw_bytes_documentation_and_required_set_are_distinct(self):
        raw = dict(source="bytes", kind="file", path=self.path.name, conditions="lab")
        watch = self.watch(raw, spec(), spec("docs", "description"))
        initial = watch.observe()
        self.row["required"].reverse()
        self.write(sort_keys=True, indent=3)
        reformatted = watch.observe()
        self.assertNotEqual(initial[0]["observed"], reformatted[0]["observed"])
        self.assertEqual(initial[1]["assumptions_sha256"], reformatted[1]["assumptions_sha256"])
        self.assertEqual([r["observed"] for r in initial[1:]], [r["observed"] for r in reformatted[1:]])
        self.scalar["description"] = "New wording"
        self.write()
        changed = watch.observe()
        self.assertEqual(changed[1]["observed"], initial[1]["observed"])
        self.assertNotEqual(changed[2]["observed"], initial[2]["observed"])
        self.schemas["Alias"]["description"] = "Local annotation"
        self.write()
        latest = watch.observe()
        self.assertNotEqual(latest[2]["observed"], changed[2]["observed"])
        self.assertNotIn("Local annotation", str(latest))
        self.assertNotIn("New wording", str(latest))

    def test_unsupported_schema_and_references_never_read_another_file(self):
        watch = Watch.preview(self.root, dict(workspace="lab", sources=[spec()]))
        initial, = watch.observe()
        for target, reason in [(ref("Alias"), "reference_cycle"), (ref("Missing"), "reference_missing"),
                               ({"$ref": "https://invalid.example/other.json"}, "external_reference"),
                               ({"$ref": "relative.json#/components/schemas/Count"}, "external_reference"),
                               ({"$ref": "#/definitions/Count"}, "unsupported_reference"),
                               (ref("Count") | dict(minimum=1), "reference_siblings"),
                               (dict(allOf=[ref("Count")]), "unsupported_schema"),
                               (dict(type="integer", minimum=0, oneOf=[]), "unsupported_schema"),
                               (dict(type="integer", minimum=0, writeOnly=True), "unsupported_schema")]:
            with self.subTest(target=target):
                self.schemas["Alias"] = target
                self.write()
                paths = []
                original = Path.open

                def tracked(path, *args, **kwargs):
                    paths.append(path)
                    return original(path, *args, **kwargs)

                with patch.object(Path, "open", tracked):
                    row, = watch.observe()
                self.assertEqual(paths, [self.path])
                self.assertEqual((row["state"], row["reason"]), ("unavailable", reason))
                self.assertNotEqual(row["observed"], initial["observed"])
                self.assertNotIn("invalid.example", str(row))

    def test_invalid_missing_yaml_unknown_dialect_and_unreadable_do_not_reuse_cache(self):
        watch = self.watch()
        previous, = watch.observe()
        for payload in (b"{", b'{"a":1,"a":2}', b'{"val":NaN}', b"[" * 3000, b"\xff"):
            self.path.write_bytes(payload)
            row, = watch.observe()
            self.assertEqual((row["state"], row["reason"], row["boundary"]), ("unavailable", "invalid_json", "file"))
            self.assertNotEqual(row["observed"], previous["observed"])
        self.path.unlink()
        self.assertEqual(watch.observe()[0]["reason"], "file_unavailable")
        self.assertEqual(watch.stats["physical_reads"], 0)
        self.write()
        self.assertEqual(watch.observe()[0], previous)
        self.api["jsonSchemaDialect"] = "unknown"
        self.write()
        self.assertEqual(watch.observe()[0]["reason"], "unsupported_dialect")
        yaml = self.root / "api.yaml"
        yaml.write_bytes(b"openapi: 3.1.0\npaths: {}\n")
        self.assertEqual(self.watch(spec(path=yaml.name)).observe()[0]["reason"], "yaml_unsupported")
        with patch.object(openapi, "MAX_BYTES", 1):
            self.assertEqual(self.watch().observe()[0]["reason"], "file_too_large")

    def test_source_disappearing_or_changing_during_read_blocks_all_its_fragments(self):
        watch = Watch.preview(self.root, dict(workspace="lab", sources=[spec(), spec("other", leaf="other")]))
        self.assertTrue(all(r["state"] == "measured" for r in watch.observe()))
        with patch.object(Path, "open", side_effect=PermissionError("private path")):
            denied = watch.observe()
        self.assertEqual([r["reason"] for r in denied], ["file_unavailable"] * 2)
        self.assertNotIn("private path", str(denied))
        stat = os.fstat

        def disappear(fd):
            current = stat(fd)
            self.path.write_bytes(b"{}")
            return current

        with patch.object(openapi.os, "fstat", side_effect=disappear):
            mutated = watch.observe()
        self.assertEqual([r["reason"] for r in mutated], ["file_changed"] * 2)
        self.assertEqual(watch.stats["cache_hits"], 0)

    def test_one_snapshot_over_64_fragments_and_file_mode_cache_key_includes_parser(self):
        fields = ["charge" + str(i) for i in range(96)]
        self.schemas["Row"] = obj(**{field: ref("Count") for field in fields})
        self.write()
        raw = self.path.read_bytes()
        mtime = self.path.stat().st_mtime_ns
        watch = self.watch(*(spec(f, leaf=f) for f in fields),
                           dict(kind="file", source="raw", path="cargo.json", conditions="lab"))
        original_measure = openapi.measure

        def mutate_after_read(document, source):
            if source["source"] == fields[0]:
                self.scalar["minimum"] = 1
                self.write()
                os.utime(self.path, ns=(mtime, mtime))
            return original_measure(document, source)

        with patch.object(openapi, "measure", mutate_after_read):
            first = watch.observe()
        self.assertEqual(watch.stats, dict(physical_reads=1, parses=1, cache_hits=0, fragments=96))
        self.assertEqual(len(first), 97)
        self.assertEqual({s["state"] for s in first}, {"measured"})
        self.assertEqual({s["file_sha256"] for s in first[:-1]}, {sha256(raw).hexdigest()})
        self.assertEqual(first[-1]["observed"]["sha256"], sha256(raw).hexdigest())
        second = watch.observe()
        self.assertEqual(watch.stats["parses"], 1)
        self.assertNotEqual(first[-1]["observed"], second[-1]["observed"])
        self.assertEqual(second, watch.observe())
        self.assertEqual(watch.stats, dict(physical_reads=1, parses=0, cache_hits=1, fragments=96))
        with patch.object(openapi, "ALGORITHM", "future"):
            latest = watch.observe()
        self.assertEqual(watch.stats["parses"], 1)
        self.assertNotEqual(second[0]["observed"], latest[0]["observed"])

    def test_preview_profile_validation_and_no_implicit_access_expansion(self):
        initial = dict(workspace="lab", sources=[spec()])
        watch = Watch.preview(self.root, initial)
        self.assertFalse(self.manifest.exists())
        self.assertEqual(watch.profile_digest, sha256(canonical(["lab", [spec()]]).encode()).hexdigest())
        self.assertIsNone(watch.check_profile())
        self.assertEqual(watch.observe(), self.watch().observe())
        watch.sources[0]["path"] = "other.json"
        with self.assertRaisesRegex(ValueError, "profile changed"):
            watch.observe()
        for change in (dict(path="../cargo.json"), dict(path=".env"), dict(path="dir/.git/config"),
                       dict(path="x:/cargo.json"), dict(property="units"), dict(property=[" units"]),
                       dict(property=[]), dict(property=[0]), dict(property=["x"] * 33),
                       dict(assertion="guess"), dict(operation="GET /cargo 2XX */*"), dict(extra="other.json")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                Watch.preview(self.root, dict(workspace="lab", sources=[spec() | change]))
        for rows in ([spec(), spec()], [spec(str(n), path=f"f{n}.json") for n in range(65)],
                     [spec(str(n)) for n in range(257)]):
            with self.assertRaises(ValueError):
                Watch.preview(self.root, dict(workspace="lab", sources=rows))

    def test_manifest_change_requires_an_explicit_reopen(self):
        watch = self.watch()
        raw = self.manifest.read_bytes()
        self.assertIsNone(watch.check_profile())
        for replacement in (raw + b"\n", raw.replace(b"cargo.json", b"different.json"), b"not-json"):
            self.manifest.write_bytes(replacement)
            with self.assertRaisesRegex(ValueError, "profile changed"):
                watch.observe()
        self.manifest.unlink()
        with self.assertRaisesRegex(ValueError, "profile changed"):
            watch.check_profile()

    def test_store_semantic_change_and_rejection_are_scoped_to_the_assertion(self):
        watch = self.watch(spec(), spec("zero", "zero_allowed"))
        writer = Store(self.root / "lab.db", actor="engineer", watch=self.manifest, strict=True)
        task = writer.create_task("Cargo", "Contract", "Inspect", version="snapshot")["id"]
        writer.claim_task(task, expected_revision=1)
        entries = []
        for signal in watch.observe():
            name = signal["source"]
            entries.append(dict(kind="claim", id=name, text=signal["assertion"]))
            entries.append(dict(kind="evidence", id="proof-" + name, source=name, conditions="lab",
                                claim=name, text="Observed", stance="supports", **signal["observed"]))
        writer.checkpoint_task(task, "Finish", "Measured", expected_revision=2, release=False, entries=entries)
        reader = Store(writer.path, watch=self.manifest, actor="engineer", strict=True)

        def actions():
            result = reader.context(task_id=task, conditions="lab", for_use=True)
            return {row["id"]: row["action"] for row in result["matches"][0]["claims"]}

        self.assertEqual(actions(), dict(units="use", zero="use"))
        self.scalar["minimum"] = 1
        self.write()
        self.assertEqual(actions(), dict(units="use", zero="recheck"))
        preview = reader.scan()
        self.assertEqual([o["id"] for o in preview["tasks"][0]["observations"]], ["proof-zero"])
        before = reader.audit()
        with self.assertRaises(ConflictError):
            reader.finish_task(task, "Rejected", expected_revision=3, conclusions=["zero"])
        self.path.write_bytes(b"{")
        self.assertNotIn("use", actions().values())
        with self.assertRaises(ConflictError):
            reader.scan(confirm=preview["digest"])
        self.assertEqual(reader.audit(), before)
        self.write()
        reader.finish_task(task, "Accepted", expected_revision=3, conclusions=["units"])
        self.assertEqual(writer.handoff(task)["task"]["conclusions"], ["units"])
