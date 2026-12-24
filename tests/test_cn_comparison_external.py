"""R4: утечки эталонов, отсутствие метрик и типовые отрицательные контроли."""
import json
import tempfile
import unittest
from pathlib import Path

from experiments.cn_comparison import dialogues, history, proxies, swe
from experiments.cn_comparison.accounting import receipts


class ExternalTests(unittest.TestCase):
    def test_long_view_has_no_judge_metadata(self):
        record = dict(question_id="label_abs", answer="judge", question_type="forbidden",
                      question="Where is the locker?", question_date="now", haystack_dates=["then"],
                      haystack_session_ids=["correct-id"], answer_session_ids=["correct-id"],
                      haystack_sessions=[[dict(role="user", content="Locker A", has_answer=True)]])
        view = dialogues.long_view(record)
        self.assertEqual(view, {"question": "Where is the locker?", "time": "now",
                                "sessions": [{"time": "then", "turns": [{"role": "user", "content": "Locker A"}]}]})
        note = dialogues.observed(record)
        self.assertTrue(note["abstention"])
        self.assertNotIn("hit1", note)
        with self.assertRaises(ValueError):
            dialogues.long_view({**record, "haystack_dates": []})

    def test_chunk_clipping_rejected(self):
        original = [{"v": "🙂"}, {"v": ["one", "two"]}]
        raw = json.dumps(original, ensure_ascii=False, indent=4).encode()
        self.assertEqual(list(dialogues.stream([raw[i:i+1] for i in range(len(raw))])), original)
        with self.assertRaises(ValueError):
            list(dialogues.stream([raw[:-1]]))

    def test_locomo_view_never_exposes_answers_or_evidence(self):
        item = {"conversation": {"session_2_date_time": "then",
                                 "session_2": [{"speaker": "A", "text": "flight", "dia_id": "answer"}]},
                "qa": [{"answer": "secret", "evidence": ["answer"]}], "event_summary": "future"}
        view = dialogues.locomo_view(item, {"question": "flight?", "category": 5, "answer": "later"})
        self.assertEqual(view, dict(question="flight?", sessions=[
            dict(time="then", turns=[dict(role="A", content="flight")])]))
        self.assertEqual(dialogues.rank(view), [0])

    def test_preemptive_success_does_not_inflate_crr(self):
        row = dict(family="F11", clean=1, shifted=0, preemptive=1)
        values = proxies.shift_metrics([row])
        self.assertEqual((values["psr"], values["crr"]), (1, 0))
        self.assertTrue(proxies.shift_metrics([{**row, "clean": 0}])["crr_zero_denominator"])
        with self.assertRaises(ValueError):
            proxies.shift_metrics([row, row])

    def test_do_not_count_the_changed_fact_as_inference(self):
        item = proxies.cascade(changed=True, paraphrase=True)
        self.assertEqual(item["derived_tp"], ["route", "slot"])
        self.assertEqual(item["derived_fn"], ["invoice"])
        self.assertEqual(item["actions"]["clock"], "use")
        self.assertNotIn("venue", item["derived_tp"])

    def test_rescue_and_harm_denominator_is_all_assigned(self):
        rows = [dict(issue=i, history=mode, solved=(i == 1) != (mode == "mixed"))
                for i in (0, 1) for mode in history.MODES]
        result = history.memdev(rows)
        self.assertEqual((result["mixed"]["harm"], result["mixed"]["rescue"]), (0.5, 0.5))
        with self.assertRaises(ValueError):
            history.memdev(rows[:-1])
        with self.assertRaises(ValueError):
            history.memdev([*rows, rows[0]])

    def test_untested_archive_does_not_execute(self):
        with tempfile.TemporaryDirectory() as work:
            package = Path(work) / "swe.zip"
            package.write_bytes(b"not the frozen revision")
            with self.assertRaisesRegex(ValueError, "unexpected"):
                swe.demo(package, "must_not_be_executed")

    def test_orphan_receipt_does_not_lower_cost(self):
        from experiments.cn_comparison.protocol import PLAN_DIGEST

        with tempfile.TemporaryDirectory() as work:
            directory = Path(work) / "reader"
            directory.mkdir()
            (directory / "config.json").write_bytes(json.dumps({"plan_sha256": PLAN_DIGEST}).encode())
            (directory / "result-orphan.json").write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError, "orphan"):
                receipts(Path(work))
