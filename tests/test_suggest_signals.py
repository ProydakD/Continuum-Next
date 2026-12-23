import unittest

from continuum_next.suggestions import _summary


class SignalDiagnostics(unittest.TestCase):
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
