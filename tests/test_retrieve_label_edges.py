"""Пунктуация у меток цели и составные версии проекта."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from continuum_next import Store
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project


TOPIC = "Радиус обзора радара"
BUILD = "4.6.1-rc.3+map.8"
BASE = dict(version="r4", conditions="lab")
TARGETS = {"31 м": BASE, "54 м": dict(BASE, conditions="field"), "68 м": dict(BASE, version=BUILD)}


class RetrieveLabelEdges(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        root = Path(work.name).resolve()
        folder = root / "repo"
        folder.mkdir()
        project = ProjectStore(resolve_project(folder, root / "profile"), actor="qa")
        cls.ws = project.scope
        cls.profiles = ((project, "recall"), (Store(project.path, actor="qa"), "context"))
        cls.ids = {}
        for value, target in TARGETS.items():
            note = project.remember(TOPIC, value, source="src/radar.ts", observation=f"замер {value}",
                                    version="meter", project_version=target["version"], conditions=target["conditions"])
            cls.ids[value] = note["task_id"]

    def test_conflicts_before_search_or_selection(self):
        for suffix, fields in (
            ("условия field...", ["conditions"]),
            ("условия field.west...", ["conditions"]),
            ("среда field/west", ["conditions"]),
            ("Какая версия в среде field?", ["conditions"]),
            (f"version={BUILD}", ["version"]),
            ("version 4.6-rc.next+map.8", ["version"]),
            ("версия v1.2.3-beta.next+haul.23", ["version"]),
            ("окружение lab, ENV Lab...", ["conditions"]),
            (f"версия r4, VerSion={BUILD}..., среда lab", ["version"]),
            ("условия «lab...»", ["conditions"]),
            ('version="r4', ["version"]),
            (f"Среда field... Версия: {BUILD}", ["conditions", "version"]),
        ):
            query = f"{TOPIC}, {suffix}"
            conflicts = sorted(["query", *fields])
            for reader, search in self.profiles:
                for route in (search, "select"):
                    with self.subTest(profile=search, route=route, query=query):
                        args = dict(query=query, **BASE)
                        if route == "select":
                            args.update(task_id=self.ids["31 м"], claim_ids=["note"])
                        reply = reader.retrieve(self.ws, **args)
                        self.assertEqual((reply["route"], reply["status"], reply["reason"]),
                                         ("clarify", "needs_input", "conflicting_fields"))
                        self.assertEqual(reply["conflicts"], conflicts)
                        for key, value in args.items():
                            self.assertEqual(reply["target"][key], value)
                        self.assertIsNone(reply["result"])
                        self.assertIsNone(reply["next_page"])
                        with self.assertRaises(ValueError) as raised:
                            reader.retrieve(self.ws, mode=route, **args)
                        self.assertEqual(str(raised.exception),
                                         f"incompatible fields for {route}: {', '.join(conflicts)}")

    def assert_measurement(self, packet, value):
        current = packet.get("current", packet)
        for key, expected in TARGETS[value].items():
            self.assertEqual(current[key], expected)
        used = [(row["task_id"], c["id"], c["text"]) for row in current["matches"]
                for c in row["claims"] if c["action"] == "use"]
        self.assertEqual(used, [(self.ids[value], "note", value)])

    def test_aligned_labels_and_quoted_code_do_not_change_target(self):
        for reader, search in self.profiles:
            for suffix, value in (
                ("условия field...", "54 м"),
                (f"version={BUILD}", "68 м"),
                (f'ВЕРСИЯ «{BUILD}», version="{BUILD}"...', "68 м"),
                ("какая версия нужна? `version=7.1+rev.3`, env=lab...", "31 м"),
            ):
                with self.subTest(profile=search, suffix=suffix):
                    query = f"{TOPIC}, {suffix}"
                    reply = reader.retrieve(self.ws, query=query, **TARGETS[value])
                    self.assertEqual(reply["target"]["query"], query)
                    self.assertEqual((reply["route"], reply["status"]), (search, "ok"))
                    self.assert_measurement(reply["result"], value)

    def test_question_about_version_keeps_the_named_claim(self):
        task = self.ids["31 м"]
        for reader, profile in self.profiles:
            for suffix in ("What version was used?", "Какая версия была нужна?", "Какая версия в среде lab?"):
                with self.subTest(profile=profile, suffix=suffix):
                    query = f"{TOPIC}, {suffix}"
                    reply = reader.retrieve(self.ws, query=query, task_id=task, claim_ids=["note"], **BASE)
                    self.assertEqual((reply["route"], reply["status"]), ("select", "ok"))
                    self.assertTrue(reply["result"]["joint"]["usable"])
                    self.assertEqual(reply["result"]["task_id"], task)
                    item, = reply["result"]["included"]
                    self.assertEqual(item["text"], "31 м")

    def test_direct_search_keeps_structured_target(self):
        for reader, search in self.profiles:
            for suffix in ("условия field...", f"version={BUILD}"):
                with self.subTest(profile=search, suffix=suffix):
                    args = dict(query=f"{TOPIC}, {suffix}", strict=True, require_origin=True,
                                require_match=True, page="first", **BASE)
                    if search == "recall":
                        packet = reader.recall(**args, include_archive=False)
                    else:
                        packet = reader.context(workspace=self.ws, **args, semantic=True, for_use=True)
                    self.assert_measurement(packet, "31 м")
