import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from continuum_next import ConflictError, Store, impact
from continuum_next.planning import recommend
from continuum_next.report import render_report
from continuum_next.selection import select_claims


def contract(source="api:orders", version="v1", conditions="local"):
    return [
        {"kind": "claim", "id": "schema", "text": "Поле quantity целое"},
        {"kind": "evidence", "id": "spec", "source": source, "claim": "schema", "stance": "supports",
         "text": "Измерен контракт", "version": version, "conditions": conditions},
        {"kind": "claim", "id": "client", "text": "Клиент совместим", "requires": ["schema"]},
        {"kind": "evidence", "id": "sample", "source": "bench:other", "claim": "client",
         "text": "Контрольный пример", "stance": "supports"},
    ]


def record(store, entries=None, *, status="done", workspace="lab", related=None):
    key = store.create_task("API", "Проверка", "Сверить", workspace, related=related)["id"]
    store.claim_task(key, workspace, expected_revision=1)
    args = dict(workspace=workspace, expected_revision=2, entries=entries if entries is not None else contract())
    if status == "done":
        store.finish_task(key, "Готово", **args, conclusions=["client"])
    else:
        store.checkpoint_task(key, "Продолжить", "Замер", **args, release=status == "open")
    return key


def states(packet):
    return {c["id"]: c["state"] for c in packet["claims"]}


class ImpactTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.store = Store(Path(work.name) / "impact.sqlite3", actor="owner")
        self.reader = Store(self.store.path, actor="reader", scope="lab")
        self.change = dict(source="api:orders", previous_version="v1", version="v2",
                           conditions="local", reason="Количество теперь строка")

    def test_ten_decisions_in_one_transaction_and_one_control(self):
        ids = []
        for n in range(10):
            ids.append(record(self.store, related=ids[:1], status=["done", "active", "open"][n % 3]))
        control = record(self.store, contract("api:users"), related=ids[:1])
        other = record(self.store, workspace="foreign")
        original = {key: self.store.handoff(key) for key in ids}
        baseline = self.store.audit()
        preview = self.reader.impact(**self.change)
        self.assertEqual(preview["affected_tasks"], 10)
        self.assertEqual({t["task_id"] for t in preview["tasks"]}, set(ids))
        self.assertEqual(self.store.audit(), baseline)
        for row in preview["tasks"]:
            child = next(c for c in row["claims"] if c["id"] == "client")
            self.assertEqual(child["path"], ["client", "schema", "spec", "api:orders"])
            self.assertEqual(child["after"], "needs_revalidation")
            self.assertEqual(child["accepted"], row["status"] == "done")
        applied = self.reader.impact(**self.change, confirm=preview["digest"])
        self.assertEqual(applied["status"], "applied")
        self.assertEqual(self.reader.audit()["events"], baseline["events"] + 10)
        for key in ids:
            packet = self.reader.handoff(key)
            self.assertEqual(states(packet), {"schema": "stale", "client": "needs_revalidation"})
            self.assertEqual(self.reader.handoff(key, revision=3), original[key])
            for attr in ("conclusions", "lease_owner", "lease_until", "result", "next_step", "status"):
                self.assertEqual(packet["task"][attr], original[key]["task"][attr])
            self.assertFalse(select_claims(packet, ["client"])["included"])
            self.assertIn("Источник изменён", render_report(packet))
            self.assertEqual(packet["verifications"][0]["review_id"], preview["digest"])
        self.assertEqual(states(self.reader.handoff(control))["client"], "supported")
        self.assertEqual(states(self.store.handoff(other, "foreign"))["client"], "supported")
        self.assertNotIn(other, str(applied))
        self.assertEqual(self.reader.impact(**self.change)["affected_tasks"], 0)
        self.assertEqual(len(self.reader.bootstrap()["tasks"]), 6)
        self.assertEqual(self.reader.context("API", limit=20), self.reader.context("API", limit=20, full_scan=True))
        before = self.reader.audit()
        retry = self.reader.impact(**self.change, confirm=preview["digest"])
        self.assertEqual(retry["status"], "repeated")
        self.assertEqual(self.reader.audit(), before)
        with self.assertRaises(PermissionError):
            self.reader.impact(**self.change, workspace="foreign")
        with self.assertRaises(ConflictError):
            self.store.finish_task(ids[1], "Подтвердить", expected_revision=4, conclusions=["client"])

    def test_filtering_independent_support_and_counterexample(self):
        rows = contract()
        rows.append(dict(rows[1], id="independent", source="api:snapshot"))
        key = record(self.store, rows)
        other = [record(self.store, contract(*fields)) for fields in (
            ("docs/api:orders",), ("api:orders", "v2"), ("api:orders", "v3"), ("api:orders", "v1", "prod"))]
        rows = contract()
        rows[1]["stance"] = "contradicts"
        rows.append(dict(rows[1], id="independent", source="other", stance="supports"))
        negative = record(self.store, rows, status="open")
        preview = self.reader.impact(**self.change)
        self.assertEqual(preview["affected_tasks"], 2)
        self.reader.impact(**self.change, confirm=preview["digest"])
        self.assertEqual(states(self.reader.handoff(key))["client"], "supported")
        self.assertEqual(states(self.reader.handoff(negative))["client"], "needs_revalidation")
        for task in other:
            self.assertEqual(self.reader.get_task(task)["revision"], 3)
        packet = self.reader.handoff(key)
        self.assertEqual([o["applicability"] for o in packet["evidence"]], ["stale", "reported", "reported"])

    def test_candidate_ranges_match_replay_for_mixed_conditions_versions_and_partial_identities(self):
        from continuum_next.impact import plan

        mixed = contract()
        mixed.extend([dict(mixed[1], version="Ζ:новая", id="greek"),
                      dict(mixed[1], version="v1.1", id="suffix"),
                      dict(mixed[1], version="v1", sha256="f" * 64, id="pinned")])
        record(self.store, mixed)
        unscoped = contract(version="v0")
        del unscoped[1]["conditions"]
        record(self.store, unscoped)
        record(self.store, contract(version="2.0", conditions="elsewhere"))
        record(self.store, contract(version="v1", source="api:orders:extra"))
        for previous in (None, "v1", "v1.1", "Ζ:новая", "nonexistent"):
            for version in ("v1", "v1.1", "Ζ:новая", "♠", "0"):
                item = dict(source="api:orders", reason="Сравнить", conditions="local", version=version)
                if previous:
                    item["previous_version"] = previous
                with self.store._tx() as conn:
                    for params in (item, item | {"sha256": "a" * 64}):
                        args = (self.store, conn, "lab", [params])
                        self.assertEqual(plan(*args), plan(*args, full_scan=True))

    def test_conflict_on_changed_preview_or_payload_no_partial_write(self):
        ids = [record(self.store, status="open") for _ in range(3)]
        digest = self.reader.impact(**self.change)["digest"]
        self.store.claim_task(ids[1], expected_revision=3)
        baseline = self.reader.audit()
        with self.assertRaises(ConflictError):
            self.reader.impact(**self.change, confirm=digest)
        current = self.reader.impact(**self.change)["digest"]
        with self.assertRaises(ConflictError):
            self.reader.impact(**(self.change | {"version": "v3"}), confirm=current)
        original = self.reader._append
        attempts = 0

        def interrupt(*args):
            nonlocal attempts
            attempts += 1
            if attempts == 2:
                raise RuntimeError("interrupted")
            return original(*args)

        with patch.object(self.reader, "_append", side_effect=interrupt), self.assertRaises(RuntimeError):
            self.reader.impact(**self.change, confirm=current)
        self.assertEqual(self.reader.audit(), baseline)
        self.assertEqual(self.reader.impact(**self.change)["digest"], current)

    def test_concurrent_retry_and_late_copy(self):
        record(self.store)
        digest = self.reader.impact(**self.change)["digest"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(lambda s: s.impact(**self.change, confirm=digest)["status"],
                                     [self.store, self.reader]))
        self.assertCountEqual(statuses, ["applied", "repeated"])
        late = record(self.store, status="active")
        self.assertEqual(states(self.reader.handoff(late))["schema"], "stale")
        self.assertEqual(states(self.reader.handoff(record(self.store, contract(version="v3"))))["schema"], "supported")
        with self.assertRaises(ConflictError):
            self.store.finish_task(late, "Старый вывод", expected_revision=3, conclusions=["client"])
        for bad in ({"version": None}, {"sha256": "bad"}, {"previous_sha256": "0" * 64}, {"confirm": ""}):
            with self.assertRaises(ValueError):
                self.reader.impact(**(self.change | bad))

    def test_withdrawn_evidence_never_revived(self):
        rows = contract() + [{"kind": "withdraw", "target": "spec", "reason": "Повторить"}]
        key = record(self.store, rows, status="open")
        self.assertEqual(self.reader.impact(**self.change)["affected_tasks"], 0)
        self.assertEqual(states(self.reader.handoff(key))["schema"], "proposed")

    def test_duplicates_cannot_mask_change_or_suggest_skipping_retest(self):
        copy = dict(contract()[1], id="bare")
        del copy["version"]
        rows = contract() + [dict(contract()[1], id="another"), copy,
                             dict(kind="attempt", id="run", hypotheses=["schema"], seconds=3, cost=0,
                                  version="client1", conditions="local", text="Проверка типов",
                                  status="refuted", source="api:orders", result="Это число",
                                  retry_when="Изменился контракт")]
        key = record(self.store, rows, status="active")
        unbound = record(self.store, [rows[0], copy, *rows[2:4]])
        plan = self.store.impact(**self.change)
        self.assertEqual(plan["affected_tasks"], 1)
        self.assertEqual(len(plan["tasks"][0]["observations"]), 3)
        self.store.impact(**self.change, confirm=plan["digest"])
        self.assertEqual(self.store.get_task(unbound)["revision"], 3)
        result = self.store.handoff(key)
        self.assertTrue(next(c for c in result["verifications"] if c["target"] == "bare")["unbound"])
        self.assertEqual(states(result)["client"], "needs_revalidation")
        args = dict(task_id=key, conditions="local", version="client1")
        current = self.store.context(**args)
        self.assertEqual(current, self.store.context(**args, full_scan=True))
        self.assertEqual(current["matches"][0]["attempts"][0]["guidance"], "needs_revalidation")
        self.store.checkpoint_task(key, "Сверить", "Ещё копии", expected_revision=4, entries=[
            dict(copy, id="later"), dict(copy, id="trimmed", version=" v1 ", conditions=" local ")])
        self.assertEqual(states(self.reader.handoff(key))["schema"], "stale")

    def test_returned_version_allows_fresh_publication_not_historical_revival(self):
        first = record(self.store)
        self.store.impact(**self.change, confirm=self.store.impact(**self.change)["digest"])
        second = record(self.store, contract(version="v2"))
        back = self.change | dict(previous_version="v2", version="v1", reason="Возврат старой версии")
        self.store.impact(**back, confirm=self.store.impact(**back)["digest"])
        third = record(self.store)
        self.assertEqual([states(self.reader.handoff(k))["schema"] for k in (first, second, third)],
                         ["stale", "stale", "supported"])

    def test_checking_a_retired_copy_cannot_override_a_workspace_review(self):
        key = record(self.store, status="active")
        self.store.impact(**self.change, confirm=self.store.impact(**self.change)["digest"])
        check = dict(kind="verification", target="spec", verdict="checked", reason="Старая копия",
                     version="v1", conditions="local")
        before = self.store.audit()
        with self.assertRaisesRegex(ConflictError, "superseded"):
            self.store.verify_source(key, "spec", version="v1", conditions="local", reason="Копия", expected_revision=4)
        for entries in ([check], [dict(contract()[1], id="dupe"), dict(check, target="dupe")]):
            with self.assertRaisesRegex(ConflictError, "superseded"):
                self.store.finish_task(key, "Копия", expected_revision=4, entries=entries, conclusions=["client"])
        self.assertEqual(self.store.audit(), before)
        back = self.change | dict(previous_version="v2", version="v1")
        self.store.impact(**back, confirm=self.store.impact(**back)["digest"])
        revision = self.store.get_task(key)["revision"]
        self.store.finish_task(key, "Снова измерено", expected_revision=revision, entries=[check], conclusions=["client"])
        self.assertEqual(states(self.store.handoff(key))["client"], "supported")

    def test_copied_observation_batch_is_not_a_new_independent_vote(self):
        record(self.store)
        self.store.impact(**self.change, confirm=self.store.impact(**self.change)["digest"])
        bare = dict(contract()[1], id="dupe")
        del bare["version"]
        rows = [*contract(), bare]
        key = record(self.store, rows, status="active")
        self.assertEqual(states(self.store.handoff(key))["schema"], "stale")
        with self.assertRaises(ConflictError):
            self.store.finish_task(key, "Нельзя подтвердить по копии", expected_revision=3, conclusions=["client"])

    def test_return_without_an_intermediate_observation_retires_latest_version(self):
        for explicit in (True, False):
            source = f"schema:{explicit}"
            first = record(self.store, contract(source, "A"))
            for old, new in (("A", "B"), ("B", "C"), ("C", "A"), ("A", "C")):
                if old == "B":
                    record(self.store, contract(source, old))
                args = dict(source=source, version=new, conditions="local", reason="Смена контракта")
                if explicit:
                    args["previous_version"] = old
                plan = self.store.impact(**args)
                if new == "A" or (old, new) == ("A", "C"):
                    self.assertEqual(plan["affected_tasks"], 0)
                    self.assertEqual(plan["restorations"][0]["replaces"], {"version": old})
                applied = self.store.impact(**args, confirm=plan["digest"])
                self.assertEqual(applied["status"], "applied")
                self.assertEqual(self.store.impact(**args, confirm=plan["digest"])["status"], "repeated")
            for ver in ("A", "B", "C"):
                key = record(self.store, contract(source, ver), status="open")
                self.assertEqual(states(self.store.handoff(key))["schema"], "supported" if ver == "C" else "stale")
            self.assertEqual(states(self.store.handoff(first))["schema"], "stale")

    def test_latest_replacements_stop_after_all_distinct_fields_and_environments(self):
        source = "fixture:api"

        def item(conditions, **fields):
            return impact.change(source, reason="Сверка", conditions=conditions, **fields)

        changes = [item("linux", version="a", sha256="a" * 64), item("windows", version="a"),
                   item("mac", version="a", previous_version="explicit")]
        prior = {0: item("linux", version="old", sha256="f" * 64), 1: item("windows", version="old"),
                 2: item("mac", version="old")}

        def history():
            yield {"changes": [item("linux", version="latest"), item("mac", version="ignore")]}
            yield {"changes": [item("linux", version="earlier", sha256="c" * 64), item("windows", version="win")]}
            self.fail("unnecessary earlier reviews read")

        with patch.object(impact, "_reviews", return_value=history()):
            actual = impact._replacements(self.store, None, "lab", changes, prior)
        self.assertEqual(actual, {0: {"version": "latest", "sha256": "c" * 64},
                                  1: {"version": "win"}, 2: {"version": "explicit"}})
        with patch.object(impact, "_reviews", side_effect=AssertionError("explicit versions need no lookup")):
            self.assertEqual(impact._replacements(self.store, None, "lab", changes, {2: prior[2]}),
                             {2: {"version": "explicit"}})
        with patch.object(impact, "_reviews", return_value=iter(())):
            self.assertEqual(impact._replacements(self.store, None, "lab", changes, {1: prior[1]}),
                             {1: {"version": "old"}})

    def test_return_after_local_verification_requires_a_new_measurement(self):
        key = record(self.store, status="active")
        self.store.impact(**self.change, confirm=self.store.impact(**self.change)["digest"])
        self.store.verify_source(key, "spec", expected_revision=4, version="v2", conditions="local", reason="v2")
        back = self.change | dict(previous_version="v2", version="v1")
        plan = self.store.impact(**back)
        self.assertEqual(plan["receipt_tasks"][0]["task_id"], key)
        self.store.impact(**back, confirm=plan["digest"])
        self.assertEqual(states(self.store.handoff(key))["schema"], "stale")
        self.store.checkpoint_task(key, "Далее", "Новый замер", expected_revision=6,
                                   entries=[dict(contract()[1], id="new")])
        self.assertEqual([e["applicability"] for e in self.store.handoff(key)["evidence"]],
                         ["stale", "reported", "reported"])

    def test_copy_with_only_the_label_cannot_mask_changed_bytes(self):
        rows = contract()
        rows.append(dict(rows[1], id="partial"))
        rows[1]["sha256"] = "a" * 64
        key = record(self.store, rows, status="active")
        args = dict(source="api:orders", conditions="local", sha256="b" * 64, reason="Смена содержимого")
        plan = self.store.impact(**args)
        self.assertEqual({o["id"] for o in plan["tasks"][0]["observations"]}, {"spec", "partial"})
        self.store.impact(**args, confirm=plan["digest"])
        self.store.checkpoint_task(key, "Далее", "Копия", expected_revision=4, release=False,
                                   entries=[dict(rows[-1], id="later")])
        self.assertEqual(states(self.store.handoff(key))["schema"], "stale")
        self.store.finish_task(key, "Новый замер", expected_revision=5, conclusions=["client"],
                               entries=[dict(rows[-1], id="fresh", sha256="b" * 64)])
        self.assertEqual(states(self.store.handoff(key))["client"], "supported")

    def test_attempt_cannot_exclude_by_an_inapplicable_prerequisite_or_withdrawn_claim(self):
        args = dict(version="build", conditions="local")
        rows = contract() + [dict(kind="claim", id="h", text="Гипотеза"),
                             dict(kind="attempt", id="run", hypotheses=["h"], seconds=3, cost=0, **args,
                                  text="Проверка типов", status="refuted", result="Это число",
                                  source="bench:other", evidence_id="sample", retry_when="Смена API")]
        rows[3]["stance"] = "contradicts"
        key = record(self.store, rows, status="active")
        self.assertEqual(recommend(self.store.handoff(key), **args)["excluded_hypotheses"], ["h"])
        self.store.impact(**self.change, confirm=self.store.impact(**self.change)["digest"])
        for state in ("needs_revalidation", "withdrawn"):
            if state == "withdrawn":
                self.store.checkpoint_task(key, "Далее", "Отзыв", expected_revision=4,
                                           entries=[dict(kind="withdraw", target="client", reason="Ошибка")])
            view = self.store.context(task_id=key, **args)
            self.assertEqual(view, self.store.context(task_id=key, **args, full_scan=True))
            entry = view["matches"][0]["attempts"][0]
            self.assertEqual((entry["source_state"], entry["guidance"], entry["excludes"]),
                             (state, "needs_revalidation", []))
            self.assertFalse(recommend(self.store.handoff(key), **args)["excluded_hypotheses"])

    def test_new_version_cannot_resurrect_retired_sha(self):
        old, new = "a" * 64, "b" * 64
        rows = contract()
        rows[1]["sha256"] = old
        record(self.store, rows)
        args = dict(source="api:orders", conditions="local", sha256=new, reason="Другие байты")
        self.store.impact(**args, confirm=self.store.impact(**args)["digest"])
        rows[1].update(sha256=new, version="v2")
        record(self.store, rows)
        args = self.change | dict(version="v3", previous_version="v2")
        self.store.impact(**args, confirm=self.store.impact(**args)["digest"])
        rows[1].update(sha256=old, version="v3")
        late = record(self.store, rows, status="open")
        self.assertEqual(states(self.store.handoff(late))["schema"], "stale")

    def test_actual_review_takes_precedence_over_prior_local_check_and_late_copy(self):
        record(self.store)
        self.store.impact(**self.change, confirm=self.store.impact(**self.change)["digest"])
        key = record(self.store, contract(version="v2"), status="active")
        self.store.verify_source(key, "spec", expected_revision=3, version="v2", conditions="local", reason="v2")
        args = self.change | dict(version="v3", previous_version="v2")
        self.store.impact(**args, confirm=self.store.impact(**args)["digest"])
        for i, ver in enumerate(("v3", "v1", "v3")):
            row = dict(contract(version=ver)[1], id=f"sample-{i}")
            self.store.checkpoint_task(key, "Далее", "Результат", expected_revision=5 + i, release=False, entries=[row])
        states_by_obs = [e["applicability"] for e in self.store.handoff(key)["evidence"]]
        self.assertEqual(states_by_obs[-3:], ["reported", "stale", "reported"])
