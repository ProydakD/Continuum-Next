import json
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

from continuum_next import Store
from continuum_next.report import render_report


def example(name):
    path = Path(__file__).resolve().parents[1] / "examples" / f"{name}.json"
    return json.loads(path.read_bytes())


class HandoffReportTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = folder / "source.txt"
        self.source.write_bytes(b"one")
        watch = folder / "watch.json"
        watch.write_text(json.dumps({"workspace": "lab", "sources": [
            dict(kind="file", source="fixture", path=self.source.name, conditions="local")
        ]}), encoding="utf-8")
        self.store = Store(folder / "test.db", watch=watch, actor="pilot")
        self.key = self.store.create_task("Замер", "Сравнить", "Проверить")["id"]
        self.store.claim_task(self.key, expected_revision=1)
        self.store.finish_task(self.key, "Готово", expected_revision=2, conclusions=["size"], entries=[
            dict(kind="claim", id="size", text="Размер подходит"),
            dict(kind="evidence", id="proof", text="3", source="fixture", claim="size",
                 stance="supports", conditions="local", sha256=sha256(b"one").hexdigest()),
        ])

    def test_summary_distinguishes_acceptance_from_current_support(self):
        original = self.store.handoff(self.key)
        self.assertNotIn("Не применять", render_report(original))
        self.source.write_bytes(b"two")
        current = self.store.handoff(self.key)
        self.assertEqual(original["task"]["head"], current["task"]["head"])
        summary = render_report(current).split("<nav", 1)[0].split("<body>", 1)[1]
        self.assertIn("Принятые выводы", summary)
        self.assertIn("Не применять", summary)
        self.assertIn("Размер подходит", summary)

    def test_watch_warning_preserves_attempt_result(self):
        packet = self.store.handoff(self.key)
        packet["attempts"] = [dict(kind="attempt", id="measure", actor="pilot", revision=3,
                                   hypotheses=["size"], text="Замер", status="observed", result="3 байта",
                                   source="fixture", retry_when="После изменения", watch_issue="prerequisite")]
        html = render_report(packet)
        self.assertIn("Основание попытки не подтверждено: предпосылка.", html)
        self.assertIn("Исход зафиксирован", html)
        self.assertIn("Результат: 3 байта", html)
        packet["attempts"][0]["watch_issue"] = "<reason>"
        self.assertIn("не подтверждено: &lt;reason&gt;.", render_report(packet))

    def test_watch_digest_distinguishes_previews_of_one_revision(self):
        packet = self.store.handoff(self.key)
        self.source.write_bytes(b"two")
        current = self.store.handoff(self.key)
        self.assertNotEqual(packet["watch"]["digest"], current["watch"]["digest"])
        self.assertIn(current["watch"]["digest"], render_report(current))
        self.assertNotIn(packet["watch"]["digest"], render_report(current))
        del current["watch"]
        self.assertNotIn("Отпечаток предпросмотра", render_report(current))

    def test_long_section_has_periodic_returns_without_dropping_records(self):
        packet = self.store.handoff(self.key)
        self.assertNotIn('href="#index"', render_report(packet))
        packet["claims"].extend(dict(packet["claims"][0], id=f"sample:{i}") for i in range(44))
        html = render_report(packet)
        self.assertEqual(html.count('id="index"'), 1)
        self.assertEqual(html.count('href="#index"'), 3)
        for position in (20, 40, 45):
            self.assertIn(f"К разделам · {position} из 45", html)
        self.assertEqual(html.count("<article "), 46)

    def test_review_index_is_bounded_and_distinguishes_conflicts(self):
        packet = self.store.handoff(self.key)
        claim = packet["claims"][0]
        packet["claims"].extend(dict(claim, id=f"c{i}", state="contested") for i in range(7))
        packet["claims"].extend([dict(claim, id="old", state="stale"),
                                 dict(claim, id="pending", watch_blocked=True),
                                 dict(claim, id="removed", state="withdrawn")])
        index = render_report(packet).split("</nav>", 1)[1].split("<section>", 1)[0]
        self.assertIn("Есть противоречие (7)", index)
        self.assertIn("и ещё 2", index)
        self.assertNotIn("#entry-c5", index)
        self.assertIn("Нужна сверка (2)", index)
        self.assertIn("#entry-pending", index)
        self.assertNotIn("#entry-removed", index)
        self.assertNotIn("#entry-size", index)

    def test_plan_links_only_its_own_attempts(self):
        task = self.store.create_task("План", "Сравнить", "Начать")["id"]
        self.store.claim_task(task, expected_revision=1)
        entries = example("plan") + example("plan-failure") + example("plan-observation")
        self.store.checkpoint_task(task, "Далее", "Готово", entries=entries, expected_revision=2)
        html = render_report(self.store.handoff(task))
        plan = html.split('id="entry-compare"', 1)[1].split("</article>", 1)[0]
        self.assertIn("История попыток", plan)
        self.assertIn('href="#entry-compare-1"', plan)
        self.assertNotIn('href="#entry-trace-1"', plan)

    def test_attempt_points_to_missing_prerequisite_of_its_evidence(self):
        task = self.store.create_task("Опыт", "Исследовать", "Начать")["id"]
        self.store.claim_task(task, expected_revision=1)
        plan = example("plan")
        plan[0]["requires"] = ["timer"]
        attempt, = example("plan-observation")
        evidence = dict(kind="evidence", id="log", claim="input", text="15", stance="supports",
                        source=attempt["source"], conditions=attempt["conditions"], version="log:1")
        entries = [dict(kind="claim", id="timer", text="Таймер исправен"), *plan, evidence,
                   dict(attempt, evidence_id="log")]
        self.store.checkpoint_task(task, "Далее", "Готово", entries=entries, expected_revision=2)
        packet = self.store.handoff(task)
        self.assertEqual(packet["attempts"][0]["blocked_by"], ["timer"])
        card = render_report(packet).split('id="entry-trace-1"', 1)[1].split("</article>", 1)[0]
        self.assertIn('href="#entry-timer"', card)
