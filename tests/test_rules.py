import tempfile
import unittest
from pathlib import Path

from continuum_next import ConflictError, Store


class RulesTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.store = Store(Path(work.name) / "rules.db", actor="architect")
        self.rule = dict(key="orders.quantity", kind="business", text="Храним количество целым",
                         scope="orders", reason="Старый формат выгрузки", source="api:orders",
                         version="1", conditions="local")

    def test_diff_distinguishes_republication_from_continuing_support(self):
        store = self.store
        key = store.publish_rule(**self.rule, expected_revision=0)["id"]
        store.publish_rule(**dict(self.rule, version="2", text="Используем строки"), expected_revision=1)
        store.retire_rule(self.rule["key"], "не применять", expected_revision=2)
        revised = store.task_diff(key, from_revision=1, to_revision=2)
        claim, = revised["claims"]
        proof, = revised["evidence"]
        self.assertEqual((claim["id"], proof["id"]), ("rule", "primary"))
        for row in (claim, proof):
            self.assertEqual(row["before"]["state"], row["after"]["state"])
            self.assertEqual((row["before"]["published"], row["after"]["published"]), (1, 2))
        removed = store.task_diff(key, from_revision=2, to_revision=3)
        for group in ("claims", "evidence"):
            self.assertEqual(removed[group][0]["after"]["state"], "withdrawn")

    def test_rules_digest_prevents_skipping_updated_and_retired_records(self):
        for key in "abc":
            self.store.publish_rule(**(self.rule | {"key": key}), expected_revision=0)
        first = self.store.project_rules(scope="orders", limit=1)
        self.assertEqual([r["key"] for r in first["rules"]], ["c"])
        pin = dict(scope="orders", before_seq=first["before_seq"], digest=first["digest"])
        self.assertEqual([r["key"] for r in self.store.project_rules(**pin)["rules"]], ["b", "a"])
        for changed in ({"scope": "other"}, {"conditions": "prod"}, {"strict": True}):
            with self.assertRaises(ConflictError):
                self.store.project_rules(**(pin | changed))
        other = Store(self.store.path, actor="another")
        other.publish_rule(**(self.rule | dict(key="b", text="updated")), expected_revision=1)
        with self.assertRaises(ConflictError):
            self.store.project_rules(**pin)
        second = self.store.project_rules(limit=1)
        self.assertEqual(second["rules"][0]["key"], "b")
        other.retire_rule("a", "removed", expected_revision=1)
        with self.assertRaises(ConflictError):
            self.store.project_rules(before_seq=second["before_seq"], digest=second["digest"])

    def test_completed_origin_new_session_replacement_and_retirement(self):
        s = self.store
        key = s.create_task("Сверка", "Проверка API", "Далее")["id"]
        s.claim_task(key, expected_revision=1)
        s.finish_task(key, "Готово", expected_revision=2, conclusions=["integer"], entries=[
            dict(kind="claim", id="integer", text="Тип int"),
            dict(kind="evidence", id="sample", text="Тип в контракте", source="api:orders",
                 claim="integer", stance="supports", conditions="local", version="1")])
        r1 = s.publish_rule(**self.rule, expected_revision=0, origin_task=key, origin_evidence="sample")
        self.assertEqual(r1["origin"]["revision"], 3)
        self.assertEqual(s.bootstrap()["tasks"], [])
        reader = Store(s.path, actor="another")
        self.assertEqual(reader.project_rules(scope="orders")["rules"], [r1])
        self.assertEqual(reader.project_rules(scope="other")["rules"], [])
        hit = reader.context("количество")["matches"][0]
        self.assertEqual(hit["rule"]["reason"], self.rule["reason"])
        self.assertEqual(hit["claims"][0]["evidence"][0]["source"], "api:orders")
        with self.assertRaises(ConflictError):
            reader.reopen_task(r1["id"], "Попытка", "Далее", expected_revision=1)
        v2 = self.rule | dict(text="Принимаем строки", version="2", reason="Обновление формата")
        r2 = reader.publish_rule(**v2, expected_revision=1)
        self.assertEqual(r2["id"], r1["id"])
        self.assertEqual(reader.project_rules(key=r1["key"])["rules"], [r2])
        self.assertEqual(reader.context("целым")["matches"], [])
        self.assertEqual(reader.handoff(r1["id"], revision=1)["task"]["rule"]["reason"], r1["reason"])
        with self.assertRaises(ConflictError):
            reader.publish_rule(**v2, expected_revision=1)
        retired = reader.retire_rule(r2["key"], "Поле удалено", expected_revision=2)
        self.assertFalse(retired["current"])
        self.assertEqual(reader.project_rules()["rules"], [])
        self.assertEqual(reader.context("строки")["matches"], [])
        self.assertEqual(reader.context("строки", full_scan=True)["matches"], [])
        self.assertFalse(reader.context(task_id=r1["id"])["matches"][0]["claims"][0]["usable"])
        log = reader.project_rules(key=r2["key"], history=True, limit=2)
        self.assertEqual([e["action"] for e in log["events"]], ["rule_retired", "rule_published"])
        original = reader.project_rules(key=r2["key"], history=True, before_seq=log["before_seq"])
        self.assertEqual(original["events"][0]["payload"]["rule"]["text"], self.rule["text"])
        self.assertEqual(reader.project_rules("other")["rules"], [])
        self.assertEqual(reader.audit()["events"], 6)
        self.assertTrue(reader.publish_rule(**v2, expected_revision=3)["current"])

    def test_review_also_blocks_rule_and_late_copy(self):
        store = self.store
        rule = store.publish_rule(**self.rule, expected_revision=0)
        change = dict(source="api:orders", conditions="local", version="2", reason="Новый тип")
        preview = store.impact(**change)
        store.impact(**change, confirm=preview["digest"])
        self.assertFalse(store.project_rules()["rules"][0]["current"])
        self.assertEqual(store.project_rules()["rules"][0]["state"], "stale")
        self.assertEqual(store.handoff(rule["id"], revision=1)["claims"][0]["state"], "supported")
        with self.assertRaises(ConflictError):
            store.publish_rule(**self.rule, expected_revision=2)
        updated = store.publish_rule(**(self.rule | {"version": "2"}), expected_revision=2)
        self.assertTrue(updated["current"])

    def test_bad_rule_does_not_mutate_history(self):
        for bad in (dict(version=None), dict(sha256="bad"), dict(kind="unknown"), dict(scope=""),
                    dict(origin_task="nonexistent"), dict(reason="")):
            with self.assertRaises(ValueError):
                self.store.publish_rule(**(self.rule | bad), expected_revision=0)
        with self.assertRaises(ConflictError):
            self.store.publish_rule(**self.rule, expected_revision=True)
        self.assertEqual(self.store.audit()["events"], 0)

    def test_rule_preserves_transitive_prerequisites_and_separate_support(self):
        s = self.store
        key = s.create_task("Договор", "Доказательства", "Применить")["id"]
        s.claim_task(key, expected_revision=1)
        rows = []
        for child, parent in (("policy", None), ("format", "policy"), ("orders", "format")):
            rows.extend([dict(kind="claim", id=child, text=child, requires=[parent] if parent else []),
                         dict(kind="evidence", id="test." + child, text="Проверено", source="api:" + child,
                              claim=child, stance="supports", conditions="local", version="1")])
        rows.append(dict(rows[1], source="api:alternate", id="another"))
        s.finish_task(key, "Готово", expected_revision=2, conclusions=["orders"], entries=rows)
        original = s.publish_rule(**self.rule, expected_revision=0, origin_task=key, origin_evidence="test.orders")
        self.assertEqual(set(original["origin"]["basis"].values()),
                         {"policy", "format", "test.policy", "test.format", "another"})
        for source in ("api:policy", "api:alternate"):
            args = dict(source=source, conditions="local", version="2", reason="Новая основа")
            preview = s.impact(**args)
            self.assertEqual(preview["affected_tasks"], 2)
            s.impact(**args, confirm=preview["digest"])
            rule = s.project_rules()["rules"][0]
            self.assertEqual(rule["current"], source == "api:policy")
        self.assertEqual(rule["state"], "needs_revalidation")
        history = s.handoff(original["id"], revision=1)
        self.assertEqual(history["claims"][-1]["state"], "supported")
        self.assertEqual(s.context("количество"), s.context("количество", full_scan=True))

    def test_origin_does_not_silently_drop_unversioned_parent(self):
        s = self.store
        key = s.create_task("Формат", "Проверка", "Применить")["id"]
        s.claim_task(key, expected_revision=1)
        s.finish_task(key, "Готово", expected_revision=2, conclusions=["x"], entries=[
            dict(kind="claim", id="pre", text="Условие"),
            dict(kind="evidence", id="raw", text="Пример", claim="pre", stance="supports", source="note"),
            dict(kind="claim", id="x", text="Вывод", requires=["pre"]),
            dict(kind="evidence", id="report", text="Тест", claim="x", stance="supports", source="api:orders",
                 conditions="local", version="1")])
        with self.assertRaisesRegex(ValueError, "prerequisites"):
            s.publish_rule(**self.rule, expected_revision=0, origin_task=key, origin_evidence="report")
        self.assertEqual(s.project_rules()["rules"], [])

    def test_truncated_card_still_renders_without_full_rule(self):
        from continuum_next.display import render_context

        self.store.publish_rule(**(self.rule | {"reason": "д" * 1400}), expected_revision=0)
        view = self.store.context("количество", max_bytes=2048)
        self.assertTrue(view["truncated"])
        self.assertNotIn("reason", view["matches"][0]["rule"])
        self.assertIn("подробности: show", render_context(view))
