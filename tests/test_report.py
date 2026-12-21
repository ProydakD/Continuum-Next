from copy import deepcopy
from html import escape
from html.parser import HTMLParser
import json
from pathlib import Path
import tempfile
import unittest

from continuum_next import Store
from continuum_next.report import render_report


def example(name):
    return json.loads((Path(__file__).resolve().parents[1] / "examples" / f"{name}.json").read_bytes())


class Document(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.ids, self.links, self.tags, self.words = [], [], set(), []
        self.feed(html)
        self.close()
        self.text = " ".join(self.words)

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        for key, value in attrs:
            if key == "id":
                self.ids.append(value)
            if key == "href":
                self.links.append(value)

    def handle_data(self, data):
        if "body" in self.tags:
            self.words.append(data)


class ReportTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix="report-tests-"))
        self.store = Store(Path(folder) / "report.sqlite3", actor="writer")
        self.task = self.store.create_task("Экспорт", "Проверить выгрузку", "Начать с замера", version="v1")["id"]

    def report(self, revision=None):
        packet = self.store.handoff(self.task, revision=revision)
        before = deepcopy(packet)
        html = render_report(packet)
        self.assertEqual(packet, before)
        self.assertEqual(render_report(packet), html)
        doc = Document(html)
        self.assertEqual(len(doc.ids), len(set(doc.ids)))
        self.assertLessEqual(set(doc.links), {"#" + name for name in doc.ids})
        self.assertIn(packet["task"]["head"], doc.text)
        return doc

    def test_empty_ledger_and_incomplete_inputs(self):
        doc = self.report()
        self.assertIn("Начать с замера", doc.text)
        self.assertIn("Ревизия 1", doc.text)
        self.assertIn("open", doc.text)
        self.assertNotIn("article", doc.tags)
        packet = self.store.handoff(self.task)
        for incomplete in ({}, self.store.context(task_id=self.task), dict(packet, next_offset=1),
                           dict(packet, totals={"evidence": 1})):
            with self.assertRaises(ValueError):
                render_report(incomplete)

    def test_evidence_history_explains_blocked_dependencies_and_accepted_conclusion(self):
        entries = example("initial")
        entries[1].update(sha256="a" * 64, conditions="локально")
        entries.extend([{"kind": "claim", "id": "copy", "text": "Результат того же замера"},
                        dict(entries[1], id="peer", claim="copy")])
        self.store.claim_task(self.task, expected_revision=1)
        self.store.checkpoint_task(self.task, "Сверить", "Замер", expected_revision=2, entries=entries)
        reviewer = Store(self.store.path, actor="reader")
        reviewer.claim_task(self.task, expected_revision=3)
        for revision, digest in [(4, "a"), (5, "b"), (6, "a")]:
            reviewer.verify_source(self.task, "ping", conditions="локально", reason=f"Проверка {revision}",
                                   expected_revision=revision, sha256=digest * 64)
        reviewer.finish_task(self.task, "Сверка завершена", conclusions=["sla"], expected_revision=7)
        blocked = self.report(6)
        self.assertLess(blocked.text.index("Проверка 4"), blocked.text.index("Проверка 5"))
        self.assertNotIn("Проверка 6", blocked.text)
        for value in ("stale", "needs_revalidation", "Блокируют", "bench:first", "Отличия от записи: SHA-256",
                      "a" * 64, "b" * 64, "reader", "того же источника", "Отличия: SHA-256"):
            self.assertIn(value, blocked.text)
        self.assertIn("#check-2", blocked.links)
        self.assertIn("#entry-clock", blocked.links)
        done = self.report()
        for value in ("done", "verified", "supported", "Принятые выводы", "Сверка завершена"):
            self.assertIn(value, done.text)
        self.assertNotIn("Следующий шаг", done.text)

    def test_counterexample_and_withdrawal_remain_distinguishable(self):
        self.store.claim_task(self.task, expected_revision=1)
        self.store.checkpoint_task(self.task, "Сверить", "Дрейф", expected_revision=2, release=False,
                                   entries=example("initial") + example("challenge"))
        self.store.finish_task(self.task, "Снято", expected_revision=3, entries=[
            {"kind": "withdraw", "target": "drift", "reason": "Ошибка таймера"}])
        before = self.report(3)
        for value in ("contested", "needs_review", "Против", "bench:reference"):
            self.assertIn(value, before.text)
        after = self.report()
        for value in ("withdrawn", "Ошибка таймера", "Принятых выводов нет"):
            self.assertIn(value, after.text)
        self.assertNotIn("contested", after.text)

    def test_attempt_has_links_to_measurement_and_blocking_check(self):
        seen, = example("plan-observation")
        proof = {"kind": "evidence", "id": "log", "claim": "input", "source": seen["source"],
                 "text": "15", "stance": "supports", "version": "log:1", "conditions": seen["conditions"]}
        self.store.claim_task(self.task, expected_revision=1)
        self.store.checkpoint_task(self.task, "Проверить", "Замер", expected_revision=2, release=False,
                                   entries=example("plan") + [proof, dict(seen, evidence_id="log")])
        self.store.verify_source(self.task, "log", version="log:2", conditions=seen["conditions"],
                                 reason="Смена журнала", expected_revision=3)
        doc = self.report()
        self.assertIn("Сверка основания № 1", doc.text)
        self.assertIn("#entry-log", doc.links)
        self.assertIn("#check-1", doc.links)

    def test_plans_attempts_and_stream(self):
        entries = example("plan") + example("plan-failure") + example("plan-observation") + example("plan-retry")
        entries.append({"kind": "batch", "stream": "depot", "series": "stock", "source_revision": 1,
                        "changes": [[1, "A", -5], [2, "B", 8]]})
        self.store.claim_task(self.task, expected_revision=1)
        self.store.checkpoint_task(self.task, "Проверить", "Наблюдения", expected_revision=2, entries=entries)
        doc = self.report()
        for value in ("failed", "observed", "trace-v2", "Версия: v2", "missing", "export-16", "Риск: 0",
                      "Стоимость: 0", "Стенд не отвечает", "Восстановлен стенд", "fixture:export-16/trace:42",
                      "depot", "A: 45", "B: 58"):
            self.assertIn(value, doc.text)
        self.assertIn("#entry-compare", doc.links)

    def test_untrusted_fields_remain_plain_unicode_text(self):
        markup = """</title><script>1</script><img src="https://invalid/"> & '試験' 🧪"""
        value = "Д" * 1900 + "\n" + markup
        store = Store(self.store.path, actor=markup)
        task = store.create_task(markup, value, markup, version=markup)["id"]
        store.claim_task(task, expected_revision=1)
        store.checkpoint_task(task, markup, value, expected_revision=2, entries=[
            {"kind": "claim", "id": "a.1", "text": markup, "scope": markup, "test": markup},
            {"kind": "evidence", "id": "b:2", "text": markup, "claim": "a.1", "stance": "supports",
             "source": "file:///private", "conditions": markup, "version": markup}])
        html = render_report(store.handoff(task))
        doc = Document(html.encode("utf-8").decode("utf-8"))
        self.assertIn(escape(value), html)
        self.assertIn(markup, doc.text)
        self.assertIn("file:///private", doc.text)
        self.assertFalse({"script", "img", "link", "iframe", "object"} & doc.tags)
        self.assertTrue(all(link.startswith("#") for link in doc.links))
