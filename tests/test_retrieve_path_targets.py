"""Точный адрес источника и косая черта внутри значения среды."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from continuum_next import Store
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project


TARGET = dict(version="r4", conditions="zone/dev")
SOURCE = "src/fluid/tank.ts"
TOPIC = "Ёмкость цистерны"
PATHS = {
    "доки/Касса версия 47 помощь.md": "Касса 47",
    "доки/Касса версия 47/помощь.md": "Касса 47 LTS",
    "docs/Pump version 12 setup.md": "Pump 12",
    "docs/Pump.js version 12 setup.md": "Pump JS",
    "docs/Pump version 12.5.0-rc.3+lab.8.md": "Pump RC",
    "доки/Касса версия 47, инструкция.md": "Касса 47 с запятой",
    "доки/Касса версия 47 инструкция": "Касса 47 без расширения",
    "Цех версия 4 инструкция/схема.svg": "Схема цеха",
}


class RetrievePathTargets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        root = Path(work.name).resolve()
        folder = root / "repo"
        (folder / SOURCE).parent.mkdir(parents=True)
        (folder / SOURCE).write_text("const capacity = 13;\n", encoding="utf-8", newline="\n")
        project = ProjectStore(resolve_project(folder, root / "profile"), actor="qa")
        cls.ws = project.scope
        cls.profiles = ((project, "recall"), (Store(project.path, actor="qa"), "context"))

        def note(title, value, source, conditions=TARGET["conditions"]):
            return project.remember(title, value, observation=f"замер {value}", source=source,
                                    version="meter", project_version=TARGET["version"],
                                    conditions=conditions)["task_id"]

        cls.ids = {value: note("Справочник", value, path) for path, value in PATHS.items()}
        cls.ids["13 л"] = note(TOPIC, "13 л", SOURCE)
        cls.ids["29 л"] = note(TOPIC, "29 л", SOURCE, "dev")
        cls.samples = [note("Давление насоса", "3 бар", f"gauges/{i}.ts") for i in range(3)]

    def test_exact_address_even_when_only_recorded_in_the_journal(self):
        for reader, profile in self.profiles:
            for path, value in (PATHS | {SOURCE: "13 л"}).items():
                for query in (path, path.replace("/", "\\")):
                    with self.subTest(profile=profile, query=query):
                        direct = reader.next_step(self.ws, query=query, target_only=True, **TARGET)
                        self.assertEqual(direct["task"]["task_id"], self.ids[value])
                        used = [(d["claim"], d["text"]) for d in direct["decisions"] if d["action"] == "use"]
                        self.assertEqual(used, [("note", value)])
                        for mode in ("auto", "next_step"):
                            reply = reader.retrieve(self.ws, mode=mode, query=query, **TARGET)
                            self.assertEqual((reply["route"], reply["status"]), ("next_step", "ok"))
                            self.assertEqual(reply["target"]["query"], query)
                            self.assertEqual(reply["result"], direct)

    def test_case_and_directory_order_still_matter(self):
        for reader, profile in self.profiles:
            for query in (SOURCE.upper(), "fluid/src/tank.ts"):
                with self.subTest(profile=profile, query=query):
                    reply = reader.retrieve(self.ws, query=query, **TARGET)
                    self.assertEqual((reply["route"], reply["status"]), ("next_step", "insufficient"))
                    self.assertFalse(reply["result"]["decisions"])
            hit = reader.retrieve(self.ws, query=SOURCE.upper(), case_sensitive=False, **TARGET)
            self.assertEqual(hit["result"]["task"]["task_id"], self.ids["13 л"])

    def test_address_with_a_separate_environment_remains_replayable(self):
        for reader, profile in self.profiles:
            for query in (f"{SOURCE}, env=zone/dev?", f"env=zone/dev, {SOURCE}",
                          f'{SOURCE} version r4, env="zone/dev"...'):
                with self.subTest(profile=profile, query=query):
                    reply = reader.retrieve(self.ws, query=query, **TARGET)
                    self.assertEqual((reply["route"], reply["status"]), ("next_step", "ok"))
                    self.assertEqual(reply["original_query"], query)
                    self.assertEqual(reply["target"]["query"], SOURCE)
                    self.assertEqual(reply["result"], reader.next_step(**reply["target"]))
                    self.assertEqual(reply["result"]["task"]["task_id"], self.ids["13 л"])

    def test_completed_path_does_not_consume_later_target_labels(self):
        for query, fields in ((f"{SOURCE} version 3.4.RC1", ["query", "version"]),
                              (f"Какая версия v8 для {SOURCE}?", ["query", "version"]),
                              (f"Как устроен {SOURCE} в среде prod?", ["conditions", "query"]),
                              (f"{SOURCE} env prod version 1.2.3+build.9", ["conditions", "query", "version"])):
            for reader, profile in self.profiles:
                with self.subTest(profile=profile, query=query):
                    reply = reader.retrieve(self.ws, query=query, **TARGET)
                    self.assertEqual((reply["route"], reply["reason"]), ("clarify", "conflicting_fields"))
                    self.assertEqual(reply["conflicts"], fields)
                    self.assertEqual(reply["target"]["query"], query)
                    self.assertIsNone(reply["result"])
                    self.assertIsNone(reply["next_page"])

    def replay_search(self, reader, route, reply):
        self.assertEqual(reply["route"], route)
        args = reply["target"].copy()
        self.assertIs(args["require_match"], True)
        self.assertEqual(args["version"], TARGET["version"])
        if route == "recall":
            self.assertEqual(args.pop("workspace"), self.ws)
        packet = getattr(reader, route)(**args)
        self.assertEqual(reply["result"], packet)
        return packet.get("current", packet)["matches"]

    def test_question_with_composite_environment(self):
        for reader, search in self.profiles:
            for label, env, value in (("env=zone/dev", "zone/dev", "13 л"),
                                      ('env="zone/dev"', "zone/dev", "13 л"), ("env=dev", "dev", "29 л")):
                for mode in ("auto", search):
                    with self.subTest(profile=search, mode=mode, label=label):
                        args = dict(TARGET, query=f"{TOPIC}, {label}", conditions=env)
                        reply = reader.retrieve(self.ws, mode=mode, **args)
                        self.assertEqual(reply["status"], "ok")
                        self.assertEqual(reply["target"]["conditions"], env)
                        if "/" in env:
                            self.assertEqual(reply["original_query"], args["query"])
                            self.assertEqual(reply["target"]["query"], TOPIC)
                        rows = self.replay_search(reader, search, reply)
                        used = [(r["task_id"], c["id"], c["text"]) for r in rows
                                for c in r["claims"] if c["action"] == "use"]
                        self.assertEqual(used, [(self.ids[value], "note", value)])

    def test_slash_does_not_authorize_an_unrelated_topic_or_hide_a_conflict(self):
        for reader, search in self.profiles:
            with self.subTest(profile=search):
                unrelated = reader.retrieve(self.ws, query="Ёмкость аккумулятора, env=zone/dev", **TARGET)
                self.assertEqual(unrelated["status"], "insufficient")
                self.assertFalse(self.replay_search(reader, search, unrelated))
            for query in (f"{TOPIC}, env=Zone/dev", f"Какова ёмкость {SOURCE}, среда=zone/prod?",
                          "docs/Pump.js version 12 setup.md, env=zone/prod"):
                with self.subTest(profile=search, query=query):
                    reply = reader.retrieve(self.ws, query=query, **TARGET)
                    self.assertEqual((reply["route"], reply["reason"]), ("clarify", "conflicting_fields"))
                    self.assertEqual(reply["conflicts"], ["conditions", "query"])
                    self.assertIsNone(reply["result"])
                    self.assertIsNone(reply["next_page"])
                    with self.assertRaisesRegex(ValueError, f"incompatible fields for {search}: conditions, query"):
                        reader.retrieve(self.ws, mode=search, query=query, **TARGET)

    def test_stripping_a_label_cannot_start_an_unbounded_read_or_select_an_id(self):
        task = self.ids["13 л"]
        for reader, profile in self.profiles:
            for query in ("env=zone/dev", f"{task}, env=zone/dev"):
                with self.subTest(profile=profile, query=query):
                    reply = reader.retrieve(self.ws, query=query, **TARGET)
                    self.assertEqual((reply["route"], reply["status"]), ("clarify", "needs_input"))
                    self.assertEqual(reply["target"]["query"], query)
                    self.assertIsNone(reply["result"])
                    self.assertIsNone(reply["next_page"])

    def test_pages_bind_original_question_fields_mode_and_profile(self):
        for reader, search in self.profiles:
            with self.subTest(profile=search):
                args = dict(query="Давление насоса, env=zone/dev...", mode=search, limit=1, **TARGET)
                first = reader.retrieve(self.ws, **args)
                page = first["next_page"]
                self.assertTrue(page)
                for change in (dict(query='Давление насоса, env="zone/dev"'), dict(version="r5"),
                               dict(conditions="dev"), dict(mode="auto")):
                    with self.subTest(change=change), self.assertRaisesRegex(ValueError, "restart"):
                        reader.retrieve(self.ws, page=page, **(args | change))
                other = next(r for r, _ in self.profiles if r is not reader)
                with self.assertRaisesRegex(ValueError, "restart"):
                    other.retrieve(self.ws, page=page, **args)
                seen = []
                reply = first
                while True:
                    self.assertEqual(reply["original_query"], args["query"])
                    self.assertEqual(reply["target"]["conditions"], TARGET["conditions"])
                    row, = self.replay_search(reader, search, reply)
                    seen.append(row["task_id"])
                    self.assertEqual([(c["id"], c["action"], c["text"]) for c in row["claims"]],
                                     [("note", "use", "3 бар")])
                    if reply["next_page"] is None:
                        break
                    self.assertLess(len(seen), len(self.samples))
                    reply = reader.retrieve(self.ws, page=reply["next_page"], **args)
                self.assertCountEqual(seen, self.samples)
