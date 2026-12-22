import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
from pathlib import Path

from continuum_next import Store, cli


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.db = self.root / "trial.sqlite3"
        self.report = self.root / "report.xml"
        self.out = self.root / "last.json"
        self.commit = "d" * 40
        self.args = ["receipt", "--kind", "test", "--job", "check_order", "--commit", self.commit,
                     "--conditions", "qa"]

    def invoke(self, *args, exit_code=0):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = cli.main(["--db", str(self.db), "--json", *map(str, args)])
        self.assertEqual(code, exit_code, stderr.getvalue())
        if code:
            self.assertNotIn("Traceback", stderr.getvalue())
            self.assertFalse(stdout.getvalue())
            return stderr.getvalue()
        self.assertFalse(stderr.getvalue())
        return json.loads(stdout.getvalue())

    def node_report(self, body, *, suites=0, passed=0, failed=0, cancelled=0, skipped=0, todo=0):
        total = passed + failed + cancelled + skipped + todo
        stats = dict(tests=total, suites=suites, **{"pass": passed, "fail": failed},
                     cancelled=cancelled, skipped=skipped, todo=todo, duration_ms=54.1)
        footer = "".join(f"<!-- {key} {value} -->" for key, value in stats.items())
        xml = f"<testsuites>{body}{footer}</testsuites>"
        self.report.write_text(xml, encoding="utf-8")
        return [*self.args, "--junit", self.report, "--node-junit"]

    def test_node_junit_distinguishes_skips_and_cancelled_cases_from_failures(self):
        todo = '<testcase name="a"><skipped type="todo"/><failure type="testCodeFailure"/></testcase>'
        args = self.node_report(todo, todo=1)
        self.assertEqual(self.invoke(*args[:-1])["status"], "failed")
        row = self.invoke(*args, "--exit-code", 0, "--suite-digest")
        self.assertEqual((row["status"], row["counts"]["todo"], row["counts"]["failures"]), ("skipped", 1, 0))
        cancelled = ('<testsuite tests="1" failures="1" errors="0" skipped="0" disabled="0">'
                     '<testcase name="a"><failure type="cancelledByParent"/></testcase></testsuite>')
        args = self.node_report(cancelled, suites=1, cancelled=1)
        self.assertEqual(self.invoke(*args, "--exit-code", 1)["status"], "cancelled")
        args = self.node_report(todo + '<testcase name="b"><failure type="testCodeFailure"/></testcase>',
                                todo=1, failed=1)
        self.assertEqual(self.invoke(*args, "--exit-code", 1)["status"], "failed")

    def test_node_junit_separates_setup_failed_from_failed_assertion(self):
        hook = '<testcase name="a"><failure type="hookFailed"/></testcase>'
        failure = '<testcase name="b"><failure type="testCodeFailure"/></testcase>'
        args = self.node_report(hook, failed=1)
        result = self.invoke(*args, "--exit-code", 1)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["counts"]["errors"], 1)
        args = self.node_report(hook + failure, failed=2)
        result = self.invoke(*args, "--exit-code", 1)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["counts"]["failures"], 1)

    def test_node_junit_counts_nested_suites_locally_and_checks_the_footer(self):
        def suite(content, cases, failed, skipped):
            return (f'<testsuite name="s" tests="{cases}" failures="{failed}" errors="0" '
                    f'skipped="{skipped}" disabled="0">{content}</testsuite>')

        fail = '<testcase name="a" file="invisible"><failure type="testCodeFailure"/></testcase>'
        skip = '<testcase name="b" file="invisible"><skipped type="skipped"/></testcase>'
        inner = suite(fail * 2 + skip * 2, 4, 2, 2)
        args = self.node_report(suite(inner, 1, 1, 1), suites=2, failed=2, skipped=2)
        row = self.invoke(*args, "--exit-code", 1, "--suite-digest")
        self.assertNotIn("invisible", str(row))
        self.assertEqual((row["status"], row["counts"]["tests"], row["counts"]["failures"]), ("failed", 4, 2))
        for outer in (suite(inner, 4, 2, 2), suite(inner, 1, 1, 0), suite(inner, 1, 0, 1)):
            args = self.node_report(outer, suites=2, failed=2, skipped=2)
            self.invoke(*args, "--exit-code", 1, exit_code=2)
        deep = '<testcase name="alpha" file="sample.cjs"/>'
        for _ in range(33):
            deep = suite(deep, 1, 0, 0)
        args = self.node_report(deep, suites=33, passed=1)
        self.invoke(*args, "--exit-code", 0, exit_code=2)

    def test_node_junit_rejects_mismatched_counters_unknown_cases_and_missing_exit(self):
        case = '<testcase name="alpha"/>'
        args = self.node_report(case, passed=1)
        self.invoke(*args, exit_code=2)
        self.invoke(*args, "--exit-code", 0, "--pytest-summary", "1 passed", exit_code=2)
        self.assertEqual(self.invoke(*args, "--exit-code", 1)["status"], "unavailable")
        self.assertEqual(self.invoke(*args, "--exit-code", 0)["status"], "passed")
        args = self.node_report(case, suites=1)
        self.assertEqual(self.invoke(*args, "--exit-code", 0)["status"], "unavailable")
        self.invoke(*args, "--exit-code", 0, "--suite-digest", exit_code=2)
        for body in (case + case, '<testcase><error/></testcase>', '<testcase status="notrun"/>',
                     '<testcase><skipped type="todo"/><failure/></testcase>', '<testcase><skipped/></testcase>'):
            args = self.node_report(body, passed=1)
            self.invoke(*args, "--exit-code", 0, exit_code=2)
        self.report.write_text("<testsuites>" + case + "</testsuites>")
        self.invoke(*args, "--exit-code", 0, exit_code=2)

    def test_process_exit_blocks_false_success_without_inventing_failures(self):
        self.report.write_text("<testsuite><testcase/></testsuite>")
        args = [*self.args, "--junit", self.report]
        for code in (1, -9, 137):
            row = self.invoke(*args, "--exit-code", str(code))
            self.assertEqual((row["status"], row["exit_code"]), ("unavailable", code))
            self.assertEqual(row["counts"]["failures"], 0)
        self.assertEqual(self.invoke(*args, "--exit-code", "0")["status"], "passed")
        self.assertNotIn("exit_code", self.invoke(*args))
        self.report.write_text("<testsuite><testcase><failure/></testcase></testsuite>")
        self.assertEqual(self.invoke(*args, "--exit-code", "1")["status"], "failed")
        self.invoke(*self.args, "--status", "passed", "--exit-code", "1", exit_code=2)

    def test_junit_uses_cases_not_just_top_level_summary(self):
        for body, expected in (("", "unavailable"), ("<testcase/>", "passed"),
                               ("<testcase><failure/></testcase>", "failed"),
                               ("<testcase><failure/></testcase><testcase><skipped/></testcase>", "failed"),
                               ("<testcase><error/></testcase><testcase><failure/></testcase>", "failed"),
                               ("<testcase><error/></testcase>", "unavailable"),
                               ('<testcase status="notrun"/>', "skipped"),
                               ("<testcase/><testcase><skipped/></testcase>", "skipped")):
            xml = f'<testsuites xmlns="urn:demo"><testsuite>{body}<system-out>private</system-out>' \
                  '</testsuite></testsuites>'
            self.report.write_text(xml, encoding="utf-8")
            row = self.invoke(*self.args, "--junit", self.report, "--output", self.out, "--replace")
            self.assertEqual(row["status"], expected)
            self.assertEqual(row["artifact_sha256"], sha256(self.report.read_bytes()).hexdigest())
            self.assertEqual(row, json.loads(self.out.read_bytes()))
            self.assertNotIn("private", self.out.read_text(encoding="utf-8"))
        self.assertFalse(self.db.exists())

    def test_failure_is_not_hidden_by_an_error_in_the_same_case(self):
        cmd = [*self.args, "--junit", self.report, "--output", self.out, "--replace"]
        for tags in ("<failure/><error/>", "<error/><failure/><failure/>"):
            xml = f'<testsuite tests="1" failures="1" errors="1"><testcase>{tags}</testcase></testsuite>'
            self.report.write_text(xml, encoding="utf-8")
            row = self.invoke(*cmd)
            self.assertEqual(row["status"], "failed")
            self.assertEqual(row["counts"], dict(tests=1, failures=1, errors=1, skipped=0))
            self.report.write_text(xml.replace('failures="1"', 'failures="0"'), encoding="utf-8")
            self.invoke(*cmd, exit_code=2)
            self.assertEqual(json.loads(self.out.read_bytes()), row)

    def test_pytest_parent_and_subtests_require_independent_balanced_counts(self):
        body = ('<testsuites name="pytest tests"><testsuite name="pytest" tests="4" '
                'failures="0" errors="0" skipped="0"><testcase/><testcase/></testsuite></testsuites>')
        self.report.write_text(body)
        cmd = [*self.args, "--junit", self.report]
        self.invoke(*cmd, exit_code=2)
        success = "2 passed, 2 subtests passed in 123.72s (0:02:03)"
        row = self.invoke(*cmd, "--pytest-summary", success)
        self.assertEqual(row["status"], "passed")
        self.assertEqual((row["counts"]["tests"], row["counts"]["subtests_passed"]), (2, 2))
        for invalid in ("4 passed", "1 passed, 3 subtests passed", "1 failed, 1 passed, 2 subtests passed",
                        "2 passed, 2 skipped", "2 passed, 1 subtest passed, 1 subtests passed", "4 subtests passed"):
            self.invoke(*cmd, "--pytest-summary", invalid, exit_code=2)
        self.invoke(*self.args, "--status", "passed", "--pytest-summary", success, exit_code=2)
        self.report.write_text(body.replace("<testcase/>", "", 1))
        self.invoke(*cmd, "--pytest-summary", success, exit_code=2)
        failed = body.replace('failures="0"', 'failures="1"').replace(
            "<testcase/>", "<testcase><failure/></testcase>", 1)
        self.report.write_text(failed)
        self.invoke(*cmd, "--pytest-summary", success, exit_code=2)
        for outcome in ("1 failed, 2 passed, 1 subtests passed", "1 failed, 1 passed, 2 subtests passed"):
            self.assertEqual(self.invoke(*cmd, "--pytest-summary", outcome)["status"], "failed")

    def test_pytest_summary_cannot_fill_in_a_missing_case_from_the_wrapper(self):
        suite = '<testsuite tests="2" failures="0" errors="0" skipped="0"><testcase/>{}</testsuite>'
        cmd = [*self.args, "--junit", self.report, "--pytest-summary", "2 passed", "--output", self.out, "--replace"]
        complete = suite.format("<testcase/>")
        for xml in (complete, f"<testsuites>{complete}</testsuites>"):
            self.report.write_text(xml, encoding="utf-8")
            self.assertEqual(self.invoke(*cmd)["status"], "passed")
        previous = self.out.read_bytes()
        for extra in ("<testcase/>", "<testsuites><testcase/></testsuites>"):
            self.report.write_text(f'<testsuites>{suite.format("")}{extra}</testsuites>', encoding="utf-8")
            self.invoke(*cmd, exit_code=2)
            self.assertEqual(self.out.read_bytes(), previous)

    def test_suite_digest_keeps_multiplicity_but_not_runtime_noise_or_names(self):
        first = '<testcase classname="Checkout" name="check-field" time="1.0"/>'
        second = '<testcase name="Документ"><system-out>diagnostic</system-out></testcase>'
        cmd = [*self.args, "--junit", self.report, "--suite-digest"]

        def receipt(body, *extra, suite="CI"):
            self.report.write_text(f'<testsuite name="{suite}">{body}</testsuite>', encoding="utf-8")
            return self.invoke(*cmd, *extra)

        before = receipt(first + second)
        again = receipt(second.replace("diagnostic", "other") + first.replace("1.0", "7.5"))
        self.assertNotEqual(before["artifact_sha256"], again["artifact_sha256"])
        self.assertEqual(before["suite_sha256"], again["suite_sha256"])
        self.assertEqual(before["artifact_kind"], "junit")
        for name in ("Checkout", "check-field", "Документ", "diagnostic"):
            self.assertNotIn(name, str(before))
        for changed in (first, first + first, first + second + first, first + second.replace("Документ", "Акт"),
                        first.replace("Checkout", "Other") + second):
            self.assertNotEqual(receipt(changed)["suite_sha256"], before["suite_sha256"])
        self.assertNotEqual(receipt(first + second, suite="Next")["suite_sha256"], before["suite_sha256"])
        self.out.write_bytes(b"build")
        built = receipt(first + second, "--artifact", self.out)
        self.assertEqual(built["suite_sha256"], before["suite_sha256"])
        self.assertEqual(built["artifact_kind"], "file")
        self.assertEqual(built["artifact_sha256"], sha256(b"build").hexdigest())
        self.assertNotIn("suite_sha256", self.invoke(*self.args, "--junit", self.report))
        self.invoke(*self.args, "--status", "passed", "--suite-digest", exit_code=2)
        for body in ("<testsuite/>", "<testsuite><testcase/></testsuite>"):
            self.report.write_text(body, encoding="utf-8")
            self.invoke(*cmd, exit_code=2)
        self.report.write_text('<testsuite tests="2" failures="0" errors="0" skipped="0">'
                               '<testcase name="parent"/></testsuite>', encoding="utf-8")
        self.invoke(*cmd, "--pytest-summary", "1 passed, 1 subtest passed", exit_code=2)

    def test_explicit_stable_id_survives_rename_and_ambiguity_is_not_accepted(self):
        def receipt(name, stable, *, ambiguous=False, exit_code=0):
            case = f'<testcase name="{name}" {stable}/>'
            self.report.write_text(f'<testsuite>{case * (2 if ambiguous else 1)}</testsuite>', encoding="utf-8")
            return self.invoke(*self.args, "--junit", self.report, "--suite-digest", exit_code=exit_code)

        explicit = 'continuum-id="checkout.qty"'
        before = receipt("quantity", explicit)
        after = receipt("cart_quantity", explicit)
        self.assertEqual(before["suite_sha256"], after["suite_sha256"])
        self.assertNotEqual(before["artifact_sha256"], after["artifact_sha256"])
        self.assertNotEqual(before["suite_sha256"], receipt("quantity", "")["suite_sha256"])
        self.assertNotEqual(receipt("old", "")["suite_sha256"], receipt("new", "")["suite_sha256"])
        receipt("duplicate", explicit, ambiguous=True, exit_code=2)
        receipt("blank", 'continuum-id=" "', exit_code=2)

    def test_suite_artifact_must_not_be_the_report_or_its_copy(self):
        body = b'<testsuite time="1"><testcase name="alpha"/></testsuite>'
        self.report.write_bytes(body)
        build = self.root / "build"
        build.write_bytes(b"package")
        base = [*self.args, "--junit", self.report]
        cmd = [*base, "--suite-digest", "--output", self.out, "--replace"]
        self.invoke(*cmd, "--artifact", build)
        previous = self.out.read_bytes()
        alias = self.root / "same-file"
        alias.hardlink_to(self.report)
        copy = self.root / "report-copy"
        copy.write_bytes(body)
        for path in (self.report, alias, copy):
            with self.subTest(path=path.name):
                message = self.invoke(*cmd, "--artifact", path, exit_code=2)
                self.assertIn("JUnit", message)
                self.assertEqual(self.out.read_bytes(), previous)
        self.assertEqual(self.invoke(*base, "--artifact", self.report), self.invoke(*base))

    def test_bad_reports_and_foreign_paths_do_not_replace_results(self):
        self.out.write_bytes(b'{"other":true}')
        for xml in ('<testsuite tests="4"><testcase/></testsuite>', "<testsuite>",
                    '<!DOCTYPE testsuite><testsuite><testcase/></testsuite>',
                    '<testsuite failures="0"><testcase><failure/></testcase></testsuite>',
                    "<not-junit/>", "<testsuite>\x00</testsuite>"):
            self.report.write_text(xml, encoding="utf8")
            self.invoke(*self.args, "--junit", self.report, exit_code=2)
        self.invoke(*self.args, "--status", "passed", "--output", self.out, "--replace", exit_code=2)
        self.assertEqual(self.out.read_bytes(), b'{"other":true}')
        output = self.root / "build.json"
        row = self.invoke(*self.args, "--status", "passed", "--output", output, "--artifact", self.out)
        self.assertEqual(row["artifact_sha256"], sha256(self.out.read_bytes()).hexdigest())
        failed = [*self.args, "--status", "failed", "--output", output]
        self.invoke(*failed, exit_code=2)
        self.invoke(*failed, "--replace", "--conditions", "prod", exit_code=2)
        self.invoke(*failed, "--replace", "--job", "other", exit_code=2)
        self.invoke(*failed, "--replace", "--commit", "HEAD", exit_code=2)
        self.invoke(*failed, "--replace", "--artifact", output, exit_code=2)
        self.assertEqual(json.loads(output.read_bytes()), row)
        self.assertFalse(self.db.exists())

    def test_node_timeout_replaces_previous_pass_for_watch_without_revoking_history(self):
        config = self.root / "watch.json"
        config.write_text(json.dumps({"workspace": "lab", "sources": [
            dict(kind="test", source="ci:orders", job="check_order", path=self.out.name, conditions="qa",
                 commit=self.commit)]}))
        watch = ["--watch", config, "--actor", "agent"]
        key = self.invoke("new", "API", "--objective", "check", "--next", "test", "--version", self.commit)["id"]
        self.invoke(*watch, "claim", key, "--rev", "1")
        cmd = [*self.node_report('<testcase name="a"/>', passed=1), "--replace", "--output", self.out]
        self.assertEqual(self.invoke(*cmd, "--exit-code", 0)["status"], "passed")
        preview = self.invoke(*watch, "suggest", key, "--from-watch")
        self.invoke(*watch, "save", key, "--rev", "2", "--from-watch", "--accept", preview["digest"],
                    "--result", "Checked", "--next", "Inspect")

        def action():
            return self.invoke(*watch, "context", "--task", key, "--for-use")["matches"][0]["claims"][0]["action"]

        self.assertEqual(action(), "use")
        timeout = '<testcase name="a"><failure type="testTimeoutFailure"/></testcase>'
        self.node_report(timeout, cancelled=1)
        self.assertEqual(self.invoke(*cmd, "--exit-code", 1)["status"], "cancelled")
        self.assertEqual(self.invoke(*watch, "scan")["signals"][0]["state"], "cancelled")
        self.assertEqual(action(), "recheck")
        self.assertEqual(Store(self.db).handoff(key)["claims"][0]["state"], "supported")
        self.node_report(timeout, passed=1)
        self.invoke(*cmd, "--exit-code", 1, exit_code=2)
        self.assertEqual(json.loads(self.out.read_bytes())["status"], "cancelled")

    def test_watch_tracks_the_suite_and_the_build_without_runtime_noise(self):
        config = self.root / "manifest.json"
        spec = dict(kind="test", source="ci:orders", job="check_order", path=self.out.name, conditions="qa",
                    commit=self.commit)

        def configure(**fields):
            config.write_text(json.dumps({"workspace": "lab", "sources": [spec | fields]}), encoding="utf-8")

        configure(identity="suite+artifact")
        build = self.root / "build"
        build.write_bytes(b"first")
        args = ["--watch", config, "--actor", "agent"]
        cmd = [*self.args, "--junit", self.report, "--output", self.out, "--replace"]
        complete = [*cmd, "--suite-digest", "--artifact", build]
        body = '<testsuite time="1"><testcase name="alpha"/><testcase name="beta"/></testsuite>'
        self.report.write_text(body, encoding="utf-8")
        key = self.invoke("new", "API", "--objective", "Goal", "--next", "Step", "--version", self.commit)["id"]
        self.invoke(*args, "claim", key, "--rev", "1")
        first = self.invoke(*complete)
        preview = self.invoke(*args, "suggest", key, "--from-watch")
        self.invoke(*args, "save", key, "--rev", "2", "--from-watch", "--accept", preview["digest"],
                    "--result", "Checked", "--next", "Inspect")
        self.report.write_text(body.replace('time="1"', 'time="2"'), encoding="utf-8")
        self.invoke(*complete)
        self.assertEqual(self.invoke(*args, "scan")["affected_tasks"], 0)
        self.assertEqual(self.invoke(*args, "context", "--task", key, "--for-use")["matches"][0]
                         ["claims"][0]["action"], "use")
        self.report.write_text(body.replace('<testcase name="beta"/>', ''), encoding="utf-8")
        self.invoke(*complete)
        self.assertEqual(self.invoke(*args, "scan")["affected_tasks"], 1)
        self.report.write_text(body, encoding="utf-8")
        build.write_bytes(b"second")
        self.invoke(*complete)
        self.assertEqual(self.invoke(*args, "scan")["affected_tasks"], 1)
        for incomplete in (cmd, [*cmd, "--suite-digest"]):
            self.invoke(*incomplete)
            self.assertEqual(self.invoke(*args, "scan")["signals"][0]["state"], "unavailable")
            self.assertEqual(self.invoke(*args, "context", "--task", key, "--for-use")["matches"][0]
                             ["claims"][0]["action"], "recheck")
        configure(identity="suite")
        self.assertEqual(self.invoke(*args, "scan")["signals"][0]["observed"]["sha256"], first["suite_sha256"])
        configure()
        self.assertEqual(self.invoke(*args, "scan")["signals"][0]["observed"]["sha256"],
                         sha256(self.report.read_bytes()).hexdigest())
        configure(identity="unknown")
        self.invoke(*args, "scan", exit_code=2)

    def test_cli_junit_to_watch_to_suggestion_then_drift_at_same_commit(self):
        config = self.root / "manifest.json"
        config.write_text(json.dumps({"workspace": "lab", "sources": [
            dict(kind="test", source="ci:orders", job="check_order", path=self.out.name, conditions="qa",
                 commit=self.commit)]}))
        watch = ["--watch", config, "--actor", "agent"]
        task = self.invoke("new", "API", "--objective", "Проверка", "--next", "Далее", "--version", self.commit)
        key = task["id"]
        self.invoke(*watch, "claim", key, "--rev", "1")
        self.report.write_bytes(b'<testsuite tests="1"><testcase name="do-not-store"/></testsuite>')
        cmd = [*self.args, "--junit", self.report, "--output", self.out, "--replace"]
        self.invoke(*cmd)
        preview = self.invoke(*watch, "suggest", key, "--from-watch")
        self.assertEqual(preview["candidates"][0]["type"], "test")
        self.assertNotIn("do-not-store", str(preview))
        saved = self.invoke(*watch, "save", key, "--rev", "2", "--from-watch", "--accept", preview["digest"],
                            "--result", "Проверено", "--next", "Сверить", "--keep")
        self.assertTrue(saved["recorded"])
        self.assertEqual(self.invoke(*watch, "scan")["affected_tasks"], 0)
        self.report.write_bytes(b'<testsuite tests="3" failures="1" skipped="1"><testcase/>'
                                b'<testcase><failure>private</failure></testcase>'
                                b'<testcase><skipped/></testcase></testsuite>')
        self.invoke(*cmd)
        scan = self.invoke(*watch, "scan")
        self.assertEqual((scan["affected_tasks"], scan["signals"][0]["state"]), (1, "failed"))
        self.assertEqual(self.invoke(*watch, "show", key)["claims"][0]["state"], "stale")
        self.assertEqual(Store(self.db).handoff(key)["claims"][0]["state"], "supported")
        preview = self.invoke(*watch, "suggest", key, "--from-watch")
        self.assertEqual(preview["candidates"][0]["type"], "counterexample")
        self.assertNotIn("private", str(preview))
        self.invoke(*self.args, "--status", "cancelled", "--output", self.out, "--replace")
        result = self.invoke(*watch, "suggest", key, "--from-watch")
        self.assertEqual(result["skipped"][0]["reason"], "watch_cancelled")
        self.assertFalse(result["candidates"])
        self.invoke(*watch, "scan", "--confirm", scan["digest"], exit_code=3)
        self.assertEqual(Store(self.db).audit()["events"], 3)
