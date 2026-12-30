import unittest

from continuum_next.suggestions import _summary


class SignalDiagnostics(unittest.TestCase):
    def test_pytest_interruption_overrides_a_positive_footer_only(self):
        for banner in ("!!!!!!!! KeyboardInterrupt !!!!!!!!",
                       "!!!! KeyboardInterrupt: stopped !!!!",
                       "! _pytest.outcomes.Exit: stop !",
                       "!!! _pytest.outcomes.Exit: first\nsecond !!!",
                       "!!! KeyboardInterrupt: first\nsecond !!!",
                       "Tests pass, but maximum allowed warnings exceeded: 1 > 0"):
            with self.subTest(banner=banner):
                summary = _summary(f".\n{banner}\n=== 1 passed, 1 warning in 0.02s ===")
                self.assertIsNone(summary.passed)
                self.assertNotIn("stop", summary.text)
        failure = _summary("!!!! KeyboardInterrupt !!!!\n1 failed, 1 passed in 1s")
        self.assertFalse(failure.passed)
        self.assertTrue(failure.partial)
        # При пользовательском коде выхода pytest может вывести баннер после счётчиков.
        self.assertIsNone(_summary("1 passed in 0.59s\n!!! _pytest.outcomes.Exit: stop !!!").passed)
        self.assertTrue(_summary("test_KeyboardInterrupt PASSED\n1 passed in 1s").passed)

    def test_node_process_failure_is_not_counterevidence(self):
        footer = """# tests 1
# suites 0
# pass 0
# fail 1
# cancelled 0
# skipped 0
# todo 0
# duration_ms 57.1"""
        tap = "not ok 1 - case.cjs\n  failureType: 'testCodeFailure'\n  exitCode: 1\n"
        spec = footer.replace("#", "ℹ") + "\n✖ failing tests:\ntest at case.cjs:1:1\n✖ case.cjs (5ms)\n"
        self.assertIsNone(_summary(tap + footer).passed)
        self.assertIsNone(_summary(spec + "'test failed'").passed)
        self.assertFalse(_summary(spec + "Error: check").passed)

    def test_junit_process_failure_requires_more_than_a_matching_message(self):
        from xml.etree import ElementTree
        from continuum_next.node_junit import node_counts

        for body, errors in [("exitCode: 1, signal: null", 1), ("Error: test failed", 0)]:
            xml = f"""<testsuites><testcase name="case">
                <failure type="testCodeFailure" message="test failed">{body}</failure>
                </testcase><!-- tests 1 --><!-- suites 0 --><!-- pass 0 --><!-- fail 1 -->
                <!-- cancelled 0 --><!-- skipped 0 --><!-- todo 0 --><!-- duration_ms 2 -->
                </testsuites>"""
            parser = ElementTree.XMLParser(target=ElementTree.TreeBuilder(insert_comments=True))
            counts = node_counts(ElementTree.fromstring(xml, parser))
            self.assertEqual((counts["errors"], counts["failures"]), (errors, 1 - errors))

    def test_unittest_fixture_failure_is_not_counterevidence(self):
        for frame in ("setUp", "tearDown", "asyncSetUp", "asyncTearDown", "test_body"):
            output = f"""FAIL: test_body
Traceback (most recent call last):
  File "test_export.py", line 14, in {frame}
AssertionError: detail
Ran 1 test in 0.001s
FAILED (failures=1)"""
            summary = _summary(output)
            self.assertIs(summary.passed, False if frame == "test_body" else None)
            self.assertNotIn("detail", summary.text)

    def test_signal_json_rejects_lossy_conversion_before_comparison(self):
        from continuum_next.suggestions import _report

        for value in (b"1.0000000000000001", b"1e-400", b"1e9999999999999999999999"):
            with self.assertRaisesRegex(ValueError, "потеря точности"):
                _report(b'[{"actual":' + value + b'}]')
        rows, _ = _report(b'[{"actual":0.1,"expected":1.00,"cost":2e-3}]')
        self.assertEqual(rows, [{"actual": 0.1, "expected": 1.0, "cost": 0.002}])
