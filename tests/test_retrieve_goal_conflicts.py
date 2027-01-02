"""Явные метки цели в вопросе к поиску и к именованному выводу."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from continuum_next import Store
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project


# У каждого измерения свой вес и задача, но одинаковый локальный ID вывода.
TARGETS = {
    17: dict(version="v1", conditions="staging"),
    8: dict(version="v1", conditions="prod"),
    6: dict(version="v2", conditions="staging"),
    3: dict(version="v1", conditions="прод"),
    9: dict(version="релиз", conditions="staging"),
}
QUESTIONS = (
    ("Лимит экспорта, условия prod", 8),
    ("Лимит экспорта версия v2", 6),
    ("Лимит экспорта, условия прод", 3),
    ("Лимит экспорта, среда прод", 3),
    ("Лимит экспорта, окружение прод", 3),
    ("Лимит экспорта, версия релиз", 9),
    ("Export limit, environment prod", 8),
    ("Export limit, env prod", 8),
    ("Export limit, conditions прод", 3),
    ("Export limit version v2", 6),
    ("Export limit, version релиз", 9),
)
PUNCTUATED_LABELS = (
    ('Export limit, environment: "prod"', 8),
    ("Export limit, version='v2'", 6),
    ("Лимит экспорта, версия «релиз»", 9),
    ("Лимит экспорта, условия: «прод»", 3),
    ("Лимит экспорта, условия prod: результат?", 8),
)
SOURCE = "src/version v2/export.ts"


class RetrieveGoalConflicts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        root = Path(work.name).resolve()
        folder = root / "repo"
        folder.mkdir()
        cls.project = ProjectStore(resolve_project(folder, root / "profile"), actor="qa")
        cls.ws = cls.project.scope
        cls.profiles = ((cls.project, "recall"), (Store(cls.project.path, actor="qa"), "context"))
        cls.tasks = {}
        for kg, target in TARGETS.items():
            note = cls.project.remember("Лимит экспорта", f"{kg} кг", source=SOURCE, version="meter",
                                        project_version=target["version"], conditions=target["conditions"],
                                        observation=f"измерено {kg} кг. Export limit. Environment.version()")
            cls.tasks[kg] = note["task_id"]
        cls.before = cls.project.audit(cls.ws)

    def tearDown(self):
        self.assertEqual(self.project.audit(self.ws), self.before)

    def request(self, route, query, kg):
        fields = dict(query=query, **TARGETS[kg])
        if route == "select":
            fields.update(task_id=self.tasks[kg], claim_ids=["note"])
        return fields

    def assert_conflict(self, reader, request):
        reply = reader.retrieve(self.ws, **request)
        self.assertEqual((reply["route"], reply["status"], reply["reason"]),
                         ("clarify", "needs_input", "conflicting_fields"))
        self.assertIn("query", reply["conflicts"])
        self.assertEqual(reply["target"]["query"], request["query"])
        self.assertIsNone(reply["result"])
        self.assertIsNone(reply["next_page"])
        self.assertFalse(reply.get("decisions"))

    def assert_hit(self, packet, kg):
        current = packet.get("current", packet)
        for key, value in TARGETS[kg].items():
            self.assertEqual(current[key], value)
        used = [(row["task_id"], c["id"], c["text"]) for row in current["matches"]
                for c in row["claims"] if c["action"] == "use"]
        self.assertEqual(used, [(self.tasks[kg], "note", f"{kg} кг")])

    def assert_read(self, reader, route, query, kg):
        fields = self.request(route, query, kg)
        reply = reader.retrieve(self.ws, **fields)
        self.assertEqual((reply["route"], reply["status"]), (route, "ok"))
        for key, value in fields.items():
            if key != "query" or route != "select":
                self.assertEqual(reply["target"][key], value)
        packet = reply["result"]
        if route == "select":
            self.assertIs(packet["joint"]["usable"], True)
            self.assertEqual(packet["joint"]["target"], TARGETS[kg])
            self.assertEqual(packet["task_id"], self.tasks[kg])
            self.assertEqual([(c["id"], c["text"]) for c in packet["included"]], [("note", f"{kg} кг")])
        else:
            self.assert_hit(packet, kg)

    def test_auto_clarifies_conflicts_before_search_or_selection(self):
        for reader, search in self.profiles:
            for query, _ in QUESTIONS + PUNCTUATED_LABELS:
                for route in (search, "select"):
                    with self.subTest(profile=search, route=route, query=query):
                        self.assert_conflict(reader, self.request(route, query, 17))

    def test_explicit_mode_rejects_conflicts(self):
        for reader, search in self.profiles:
            for query, _ in QUESTIONS + PUNCTUATED_LABELS:
                for route in (search, "select"):
                    with self.subTest(profile=search, route=route, query=query):
                        with self.assertRaisesRegex(ValueError, "incompatible fields"):
                            reader.retrieve(self.ws, mode=route, **self.request(route, query, 17))

    def test_aligned_targets_return_the_named_measurement(self):
        for reader, search in self.profiles:
            for query, kg in QUESTIONS:
                for route in (search, "select"):
                    with self.subTest(profile=search, route=route, query=query):
                        self.assert_read(reader, route, query, kg)

    def test_aligned_punctuated_labels_allow_search_but_not_a_task_description(self):
        for reader, search in self.profiles:
            for query, kg in PUNCTUATED_LABELS:
                for mode in ("auto", search):
                    with self.subTest(profile=search, mode=mode, query=query):
                        reply = reader.retrieve(self.ws, mode=mode, query=query, **TARGETS[kg])
                        self.assertEqual(reply["route"], search)
                        self.assertEqual(reply["target"]["query"], query)
                        self.assertIsNotNone(reply["result"])
                with self.subTest(profile=search, query=query, route="select"):
                    fields = self.request("select", query, kg)
                    self.assert_conflict(reader, fields)
                    with self.assertRaisesRegex(ValueError, "incompatible fields"):
                        reader.retrieve(self.ws, mode="select", **fields)

    def test_topic_questions_do_not_name_a_target_or_override_an_id(self):
        for reader, search in self.profiles:
            for query in ("Лимит экспорта, версия файла?", "Export limit, where is version defined?",
                          "Лимит экспорта, условия отбора?", "Export limit, what version do we need?",
                          "Export limit, which version should I use?", "Лимит экспорта, какая версия используется?",
                          "Лимит экспорта, какая версия актуальна?", "Лимит экспорта, в какой среде это измерено?"):
                for route in (search, "select"):
                    with self.subTest(profile=search, route=route, query=query):
                        self.assert_read(reader, route, query, 17)
                with self.subTest(profile=search, query=query, foreign_task=True):
                    other = f"{self.tasks[8]}, {query}"
                    self.assert_conflict(reader, self.request("select", other, 17))

    def test_direct_search_uses_structured_target(self):
        for reader, search in self.profiles:
            for query, _ in QUESTIONS:
                with self.subTest(profile=search, query=query):
                    fields = dict(query=query, strict=True, require_origin=True, require_match=True,
                                  page="first", limit=5, **TARGETS[17])
                    if search == "recall":
                        packet = reader.recall(**fields, include_archive=False)
                    else:
                        packet = reader.context(workspace=self.ws, **fields, semantic=True, for_use=True)
                    self.assert_hit(packet, 17)

    def test_neutral_questions_and_same_labels_keep_the_target(self):
        questions = (
            "Каков лимит экспорта?", "Лимит экспорта, условия staging", "Лимит экспорта и условия?",
            "Каков лимит экспорта для партии?", "What is the export limit?", "Export limit and version?",
            "Export limit for this release?", "Export limit in the report", "Export limit, prod is archived",
            "Лимит экспорта, какая версия нужна?",
            "Export limit, environment staging, environment staging", "Лимит экспорта, версия v1, version v1",
        )
        for reader, search in self.profiles:
            self.assert_read(reader, "select", None, 17)
            for query in questions:
                for route in (search, "select"):
                    with self.subTest(profile=search, route=route, query=query):
                        self.assert_read(reader, route, query, 17)

    def test_values_are_case_sensitive_and_must_match_each_label(self):
        for query, kg in (("Export limit, version prod", 8), ("Export limit, conditions v1", 8),
                          ("Export limit, version unlisted", 17),
                          ("Export limit, where is version red?", 17), ("Export limit, what version unlisted?", 17),
                          ("Лимит экспорта, где версия v2?", 17), ("Лимит экспорта, в какой среде prod?", 17),
                          ("Export limit, env=eu/qa", 17), ("Export limit, version 3.4.RC1", 17),
                          ("Лимит экспорта, среда Прод", 3), ("Export limit, env STAGING", 17),
                          ("Лимит экспорта, версия Релиз", 9), ("Export limit, version V1", 17),
                          ("Export limit, env prod, условия staging", 17),
                          ("Лимит экспорта, версия v1, version v2", 17)):
            for reader, search in self.profiles:
                for route in (search, "select"):
                    with self.subTest(profile=search, route=route, query=query):
                        self.assert_conflict(reader, self.request(route, query, kg))

    def test_address_is_not_a_label_or_a_task_description(self):
        for reader, search in self.profiles:
            for query in (SOURCE, SOURCE.replace("/", "\\"), "Environment.version()"):
                with self.subTest(profile=search, query=query):
                    reply = reader.retrieve(self.ws, query=query, **TARGETS[17])
                    self.assertEqual((reply["route"], reply["status"]), ("next_step", "ok"))
                    self.assertEqual(reply["result"]["task"]["task_id"], self.tasks[17])
                    self.assert_conflict(reader, self.request("select", query, 17))

    def test_free_search_distinguishes_topics_and_inline_code_from_labels(self):
        neutral = (
            "Export limit and version control?", "Export limit, environment variable?",
            "Лимит экспорта и среда выполнения?", "Лимит экспорта: условия использования?",
            "Лимит экспорта, какова версия программы?", "Export limit, `const env = qa;`",
            "Лимит экспорта, `let version = v2;`",
        )
        for reader, search in self.profiles:
            for query in neutral:
                with self.subTest(profile=search, query=query):
                    self.assert_read(reader, search, query, 17)
            for query in ("Export limit, `const env = qa;`, env prod", "Export limit, version=control",
                          "Лимит экспорта, условия: прод", "Export limit, environment: variable"):
                with self.subTest(profile=search, query=query):
                    self.assert_conflict(reader, self.request(search, query, 17))

    def test_continuation_pins_original_question_and_both_target_fields(self):
        for reader, search in self.profiles:
            fields = dict(query="Лимит экспорта, условия staging", limit=1, **TARGETS[17])
            page = reader.retrieve(self.ws, **fields)["next_page"]
            self.assertTrue(page)
            self.assertEqual(reader.retrieve(self.ws, page=page, **fields)["route"], search)
            for change in (dict(query="Лимит экспорта, среда staging"), dict(version="v2"),
                           dict(conditions="prod", query="Лимит экспорта, условия prod")):
                with self.subTest(profile=search, change=change), self.assertRaisesRegex(ValueError, "restart"):
                    reader.retrieve(self.ws, page=page, **(fields | change))
