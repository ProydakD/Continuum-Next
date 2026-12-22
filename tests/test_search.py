import tempfile
import unittest
from pathlib import Path

from continuum_next import Store
from continuum_next.ledger import canonical


class ProjectSearch(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.store = Store(Path(work.name) / "search.sqlite", actor="search")
        self.target = self.store.create_task("Сбой авторизации", "Забытый режим", "Воспроизвести",
                                             version="v1")["id"]
        self.store.claim_task(self.target, expected_revision=1)
        self.store.checkpoint_task(self.target, "Проверить заново", "Ответ получен", expected_revision=2,
                                   release=False, entries=[
            {"kind": "claim", "id": "test.mode:v2_03", "text": "Режим зависит от ключа"},
            {"kind": "evidence", "id": "probe", "text": "Нет нового ключа", "stance": "supports",
             "claim": "test.mode:v2_03", "source": "client/spec#57", "version": "old", "conditions": "dev"},
        ])

    def find(self, query, **kwargs):
        indexed = self.store.context(query, **kwargs)
        self.assertEqual(self.store.context(query, full_scan=True, **kwargs), indexed)
        return [r["task_id"] for r in indexed["matches"]]

    def test_russian_inflections_and_literal_codes(self):
        for word in ("авторизация", "АВТОРИЗАЦИЕЙ", "авторизацию", "авторизациями", "авторизациях",
                     "ключом", "ключей", "режима", "client/spec#57", "test.mode:v2_03", self.target):
            with self.subTest(word=word):
                self.assertEqual(self.find(word), [self.target])
        for index in range(6):
            self.store.create_task("Test mode v2 03", "test.mode:v2_03", str(index))
        self.assertEqual(self.find("TEST.mode:V2_03", limit=1), [self.target])
        other = self.store.create_task("Сосед", "Код", "Шаг")["id"]
        self.store.claim_task(other, expected_revision=1)
        self.store.finish_task(other, "OK", expected_revision=2, entries=[
            {"kind": "claim", "id": "TEST.mode:V2_03", "text": "Режим без ключа"},
        ])
        self.assertEqual(self.find("test.mode:v2_03", limit=1), [self.target])
        self.assertEqual(self.find("TEST.mode:V2_03", limit=1), [other])

    def test_optional_concepts_project_aliases_and_isolation(self):
        self.assertEqual(self.find("login"), [])
        for index in range(7):
            self.store.create_task(f"Ошибка очереди {index}", "Регистрация", "Решить")
        foreign = self.store.create_task("Ошибка входа", "login", "Решить", workspace="foreign")["id"]
        for query in ("авторизация", "ошибка входа", "login", "вход"):
            matches = self.find(query, semantic=True)
            self.assertEqual(matches[0], self.target)
            self.assertNotIn(foreign, matches)
        self.assertNotIn(self.target, self.find("ошибка входа"))
        self.assertNotIn(self.target, self.find("выход", semantic=True))
        self.assertEqual(self.find("core.api", semantic=[["core.api", "режим"]]), [self.target])
        self.assertEqual(self.find("core.api", semantic=True), [])
        self.assertEqual(self.find("login", workspace="foreign", semantic=True), [foreign])

    def test_ambiguous_expansion_does_not_depend_on_group_order(self):
        left = self.store.create_task("alpha beta", "UI", "Next")["id"]
        right = self.store.create_task("gamma beta", "UI", "Next")["id"]
        common = self.store.create_task("beta", "UI", "Next")["id"]
        groups = [["alpha", "beta"], ["gamma", "beta"]]
        for aliases in (groups, groups[::-1], [g[::-1] for g in groups]):
            self.assertEqual(self.find("alpha gamma", semantic=aliases), [right, left])
            self.assertIn(common, self.find("alpha", semantic=aliases))
            self.assertIn(common, self.find("alpha beta gamma", semantic=aliases))
        only_gamma = self.store.create_task("gamma", "UI", "Next")["id"]
        self.assertNotIn(only_gamma, self.find("alpha", semantic=groups))

    def test_explicit_aliases_do_not_outvote_an_independent_concept(self):
        complete = self.store.create_task("login timeout", "Wait", "Check")["id"]
        repeat = self.store.create_task("login auth", "Wait", "Check")["id"]
        query = "login auth timeout"
        self.assertEqual(self.find(query, semantic=True, limit=1), [complete])
        self.assertEqual(self.find(query, limit=1), [repeat])
        self.assertEqual(self.find("вход авторизация login timeout", semantic=True, limit=1), [complete])
        custom = [["login", "portal"], ["portal", "office"]]
        self.store.create_task("portal office login", "Wait", "Check")
        self.assertEqual(self.find("login office portal timeout", semantic=custom, limit=1), [complete])
        self.assertEqual(self.find("login office portal timeout", semantic=custom[::-1], limit=1), [complete])

    def test_semantic_identifier_variants_use_existing_whole_terms(self):
        long_form = self.store.create_task("refreshToken", "UI", "Review")["id"]
        self.store.claim_task(long_form, expected_revision=1)
        self.store.finish_task(long_form, "Done", expected_revision=2, entries=[
            {"kind": "claim", "id": "refreshToken", "text": "Поле сессии"}])
        self.store.create_task("Refresh", "UI", "Review")
        self.assertEqual(self.find("refresh token", semantic=True, limit=1), [long_form])
        self.assertEqual(self.find("refresh_token", semantic=True, limit=1), [long_form])
        self.assertNotIn(long_form, self.find("refresh_token"))
        other = self.store.create_task("refresh_token", "UI", "Review")["id"]
        self.assertEqual(self.find("refreshToken", semantic=True), [long_form, other])
        self.assertEqual(self.find("refresh_token", semantic=True, limit=1), [other])
        http = self.store.create_task("http-server-error", "UI", "Review")["id"]
        self.assertEqual(self.find("HTTPServerError", semantic=True), [http])
        self.assertEqual(self.find("HTTPServerError"), [])
        self.assertEqual(self.find("refreshTokenExtra", semantic=True), [])
        self.store.create_task("carpet", "UI", "Review")
        self.assertEqual(self.find("car pet", semantic=True), [])

    def test_split_code_needs_real_camel_boundaries_not_just_folded_letters(self):
        carpet = self.store.create_task("carpet", "app", "Next")["id"]
        wrong = self.store.create_task("caRpet", "app", "Next")["id"]
        proper = self.store.create_task("client.carPet", "app", "Next")["id"]
        for query in ("car_pet", "car-pet", "где car_pet"):
            with self.subTest(query=query):
                found = self.find(query, semantic=True)
                self.assertIn(proper, found)
                self.assertNotIn(carpet, found)
                self.assertNotIn(wrong, found)
        upper = self.store.create_task("HTTPServerDelay", "app", "Next")["id"]
        self.assertEqual(self.find("http_server_delay", semantic=True), [upper])
        self.assertEqual(self.find("http_server_delay"), [])
        self.assertEqual(self.find("car_pet"), [])

    def test_compound_segments_survive_namespaces_and_extensions(self):
        names = ("client.refresh_token", "refresh_token.json", "cfg::refresh-token:field")
        targets = [self.store.create_task(name, "UI", "Next")["id"] for name in names]
        self.store.create_task("client.prefix_refresh_token", "UI", "Next")
        self.store.create_task("client.refresh_token_extra", "UI", "Next")
        self.assertCountEqual(self.find("refreshToken", semantic=True), targets)
        self.assertEqual(self.find("refreshToken"), [])
        self.store.rebuild_index()
        self.assertCountEqual(self.find("refreshToken", semantic=True), targets)

    def test_code_variant_and_its_alias_do_not_outvote_exact_title(self):
        for code, variant in (("refresh_token", "refresh-token"), ("error-code", "error_code"),
                              ("HTTP_server_error", "http-server-error"), ("syncQueue", "sync-queue")):
            with self.subTest(code=code):
                exact = self.store.create_task(code, "UI", "Check")["id"]
                alternative = self.store.create_task("rotate " + variant, "UI", "Check")["id"]
                self.store.rebuild_index()
                for group in ([code, "rotate"], [code, "rotate", variant]):
                    self.assertEqual(self.find(code, semantic=[group], limit=1), [exact])
                    self.assertIn(alternative, self.find(code, semantic=[group]))
                self.assertEqual(self.find(code, limit=1), [exact])

    def test_exact_source_with_stop_words_and_path_separators(self):
        names = ["of/in", "AND#to", "где/и", "in@the", "of\\in"]
        self.store.checkpoint_task(self.target, "Шаг", "Итог", expected_revision=3, entries=[
            {"kind": "evidence", "id": f"ref{i}", "text": "Ручной замер", "source": name,
             "claim": "test.mode:v2_03", "stance": "supports"} for i, name in enumerate(names)])
        self.store.create_task("of in the", "для и", "Next")
        for name in names:
            self.assertEqual(self.find(name.casefold()), [self.target])
        self.assertEqual(self.find("the/in"), [])
        for noise in ("...", "//", "the and in", "где и"):
            with self.assertRaises(ValueError):
                self.store.context(noise)

    def test_literal_ids_even_when_words_are_stopwords(self):
        examples = ["a-", "AND::", "of_", "a."]
        self.store.checkpoint_task(self.target, "Далее", "Наблюдения", expected_revision=3, entries=[
            {"kind": "claim", "id": key, "text": "Режим"} for key in examples
        ])
        for key in examples:
            with self.subTest(key=key):
                self.assertEqual(self.find(key), [self.target])

    def test_only_latest_rule_searchable_after_replacement_and_retirement(self):
        opts = dict(kind="architecture", source="ADR:1", scope="client", reason="Поддержка миграции",
                    conditions="dev")
        self.store.publish_rule("cart", "Использовать legacy", version="a", expected_revision=0, **opts)
        current = self.store.publish_rule("cart", "Использовать modern", version="b", expected_revision=1, **opts)
        self.assertEqual(self.find("legacy"), [])
        self.assertEqual(self.find("modern"), [current["id"]])
        rule = self.store.context("cart")["matches"][0]["rule"]
        self.assertEqual(rule["source"], "ADR:1")
        self.assertTrue(rule["usable"])
        self.store.retire_rule("cart", reason="Архив", expected_revision=2)
        self.assertEqual(self.find("cart"), [])
        self.assertEqual(self.find("modern"), [])
        card = self.store.context(task_id=current["id"])["matches"][0]
        self.assertTrue(card["rule"]["retired"])
        self.assertFalse(card["rule"]["usable"])

    def test_bulk_review_does_not_copy_replacement_text_into_search(self):
        args = dict(source="client/spec#57", conditions="dev", version="bulkRelease", reason="bulkMarker")
        preview = self.store.impact(**args)
        self.store.impact(**args, confirm=preview["digest"])
        self.assertEqual(self.store.handoff(self.target)["claims"][0]["state"], "stale")
        for query in ("bulkRelease", "bulkMarker"):
            self.assertEqual(self.find(query), [])
        self.assertEqual(self.find("client/spec#57"), [self.target])
        self.store.rebuild_index()
        self.assertEqual(self.find("bulkMarker"), [])

    def test_verification_hits_follow_the_current_check_not_the_history(self):
        self.store.verify_source(self.target, "probe", expected_revision=3, conditions="dev", version="newTag",
                                 reason="tracerTag")
        for query in ("newTag", "tracerTag"):
            self.assertEqual(self.find(query), [self.target])
        limited = self.store.context("tracerTag", for_use=True)
        self.assertNotIn("tracerTag", canonical(limited))
        self.assertEqual(limited["matches"][0]["claims"][0]["action"], "recheck")
        self.store.verify_source(self.target, "probe", expected_revision=4, conditions="dev", version="old",
                                 reason="replacementTag")
        self.assertEqual(self.find("tracerTag"), [])
        self.assertEqual(self.find("replacementTag"), [self.target])
        self.store.rebuild_index()
        self.assertEqual(self.find("replacementTag"), [self.target])

    def test_matching_does_not_make_stale_evidence_usable(self):
        self.store.verify_source(self.target, "probe", expected_revision=3, conditions="dev", version="new",
                                 reason="Смена поставщика")
        result = self.store.context("login", semantic=True, conditions="dev", version="v1")
        self.assertEqual(result["matches"], self.store.context("авторизации", conditions="dev",
                                                               version="v1")["matches"])
        claim = result["matches"][0]["claims"][0]
        self.assertEqual(claim["state"], "stale")
        self.assertFalse(claim["usable"])
        self.assertFalse(claim["evidence"][0]["active"])
        self.assertEqual(self.store.handoff(self.target, revision=3)["claims"][0]["state"], "supported")

    def test_limits_and_malformed_concepts(self):
        invalid = [None, 1, [], {}, "yes", [None], [["a"]], [["one", "one"]], [["one", "x" * 65]],
                   [["one", "три слова"]], [["ok", 1]], [["a", "b"]] * 65, [[str(i) for i in range(17)]]]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.store.context("login", semantic=value)
        with self.assertRaises(ValueError):
            self.store.context("login", full_scan=1)
        # Более 500 различных токенов в фокусе: запрос разбивается на несколько SQL-порций.
        objective = " ".join(chr(0x4e00 + i) for i in range(600))
        anchor = self.store.create_task("Узел", objective, "Шаг")["id"]
        first = self.store.create_task(objective[0], "Пример", "Шаг")["id"]
        last = self.store.create_task(objective[-1], "Пример", "Шаг")["id"]
        opts = dict(task_id=anchor, max_bytes=2048)
        self.assertEqual(self.find(None, **opts), [anchor, last, first])
        self.assertLessEqual(len(canonical(self.store.context(**opts)).encode()), 2048)

    def test_large_rule_origin_does_not_displace_card(self):
        task = self.store.create_task("Расчёт", "Проверка", "Готово")["id"]
        self.store.claim_task(task, expected_revision=1)
        # 31 промежуточный вывод + 31 источник. Длинные имена остаются в истории.
        records, parent = [], []
        for i in range(31):
            name, source = f"n{i}" + "x" * 60, f"s{i}" + "y" * 60
            records.extend([
                dict(kind="claim", id=name, text="x", requires=parent),
                dict(kind="evidence", id=source, source=f"s{i}", version="a", claim=name, conditions="dev",
                     text="y", stance="supports"),
            ])
            parent = [name]
        records.extend([dict(kind="claim", id="total", text="Итог", requires=parent),
                        dict(kind="evidence", id="test", source="memo", version="a", conditions="dev",
                             claim="total", text="OK", stance="supports")])
        self.store.finish_task(task, "OK", expected_revision=2, entries=records, conclusions=["total"])
        published = self.store.publish_rule("total", "Количество", kind="business", scope="client",
                                            reason="Основание", source="memo", version="a", conditions="dev",
                                            origin_task=task, origin_evidence="test", expected_revision=0)
        opts = dict(task_id=published["id"], max_bytes=2048, limit=1)
        result = self.store.context(**opts)
        self.assertEqual(result, self.store.context(**opts, full_scan=True))
        self.assertLessEqual(len(canonical(result).encode()), 2048)
        card = result["matches"][0]
        self.assertTrue(card["truncated"])
        self.assertNotIn("usable", card["rule"])
        self.assertEqual(card["rule"]["origin"], {"task_id": task, "revision": 3, "basis_count": 62})
        full = self.store.context(**(opts | {"max_bytes": 65536}))["matches"][0]
        self.assertEqual(full["rule"]["origin"], published["origin"])
        self.assertTrue(full["rule"]["usable"])
