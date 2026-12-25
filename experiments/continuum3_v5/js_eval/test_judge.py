"""Автономные контроли контракта судьи без корпуса, Docker, JS и реальных данных."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch as replace

from . import Judge, check_patch, patch_sha256
from .checks import passed_count, probes_ok, runner_ok, transcript
from .sandbox import IMAGE, canonical, command, digest, tree_hash


class ContractTests(unittest.TestCase):
    def test_patch_hash_is_canonical_not_whitespace_insensitive(self):
        first = {"a.js":"я\n", "b.js":"€"}
        self.assertEqual(patch_sha256(first), digest('{"a.js":"я\\n","b.js":"€"}'.encode()))
        self.assertEqual(patch_sha256(first), patch_sha256(dict(reversed(list(first.items())))))
        self.assertNotEqual(patch_sha256(first), patch_sha256({**first,"a.js":"я\r\n"}))

    def test_exact_scope_only(self):
        meta = {"editable":["src/example.js"]}
        check_patch(meta, {})
        check_patch(meta, {"src/example.js":"ok"})
        for bad in ["src/../src/example.js","./src/example.js","src\\example.js","test.js","/etc/config",
                    "SRC/example.js", "src/example.js:another", ".git/config", "test_argv"]:
            with self.subTest(path=bad), self.assertRaises(ValueError):
                check_patch(meta, {bad:""})
        for value in [None,False,[],{"x":"x"},"\x00","\ud800"]:
            with self.assertRaises(ValueError):
                check_patch(meta, {"src/example.js":value})

    def test_no_write_mounts_no_network_no_shell(self):
        cmd = command("spec", Path("temporary/tree"), Path("temporary/deps"), ["node","--test"])
        self.assertEqual(cmd[-3:], [IMAGE, "node", "--test"])
        for flag in ["--pull=never","--network=none","--user=1000:1000","--read-only","--cap-drop=ALL",
                     "--security-opt=no-new-privileges","--log-driver=none"]:
            self.assertIn(flag,cmd)
        mounts = [x for x in cmd if x.startswith("type=bind")]
        self.assertEqual(len(mounts),2)
        self.assertTrue(all(x.endswith(",readonly") for x in mounts))
        self.assertFalse(any("allow-child-process" in part for part in cmd))
        with self.assertRaises(ValueError):
            command("spec", Path("temporary/tree"), None, ["bash"])

    def test_counters_even_with_zero_exit(self):
        final = " In total, 5 of 5 tests passed in 1.0 secs.\n"
        row = " Testing sample... 5 of 5 tests passed in 0 ms\n"
        self.assertEqual(passed_count("big",row+final),5)
        for malformed in [final,row+final+final,row.replace("5 of","4 of")+final,row+final.replace("5 of","4 of")]:
            self.assertEqual(passed_count("big",malformed),0)
        self.assertEqual(passed_count("qunit","    PASS: 5  FAIL: 0  TOTAL: 5\n"),5)
        self.assertEqual(passed_count("qunit","    PASS: 4  FAIL: 1  TOTAL: 5\n"),0)
        self.assertEqual(passed_count("qunit","    PASS: 4  FAIL: 0  TOTAL: 5\n"),0)

    def test_pending_exception_is_narrow(self):
        output = "  5 passing (4ms)\n  1 pending\n"
        self.assertEqual(passed_count("mocha_one_pending",output),5)
        self.assertEqual(passed_count("mocha",output),0)
        self.assertEqual(passed_count("mocha_one_pending",output.replace("1 pending","2 pending")),0)
        self.assertEqual(passed_count("mocha_one_pending",output + "  1 failing\n"),0)

    def test_node_summary(self):
        text = "ℹ tests 3\nℹ pass 3\nℹ fail 0\nℹ cancelled 0\nℹ skipped 0\nℹ todo 0\n"
        self.assertEqual(passed_count("node",text),3)
        self.assertEqual(passed_count("node",text.replace("pass 3","pass 2")),0)
        self.assertEqual(passed_count("node",text.replace("skipped 0","skipped 1")),0)
        self.assertEqual(passed_count("node",text + "ℹ pass 3\n"),0)

    def test_untrusted_output_needs_complete_attestation(self):
        text = " ✔ expected name\n  1 passing (20ms)\n"
        config = {"kind":"mocha","count":1,"transcript":transcript(text),"stderr_sha256":digest(b"")}
        result = {"exit_code":0, "stdout":text.replace("20ms","42ms"),"stderr_sha256":digest(b"")}
        self.assertTrue(runner_ok(config,result))
        self.assertFalse(runner_ok(config,{**result,"exit_code":1}))
        self.assertFalse(runner_ok(config,{**result,"stdout":""}))
        self.assertFalse(runner_ok(config,{**result,"stdout":text.replace("expected","unknown")}))
        self.assertFalse(runner_ok(config,{**result,"stderr_sha256":digest(b"additional")}))

    def test_probe_comparison_is_type_sensitive(self):
        probes = [{"expected":{"value":True}}]
        for output in ["","[]",'[{"value":1}]','[{"value":true},{"value":true}]',"[null]"]:
            self.assertFalse(probes_ok(probes,{"exit_code":0,"stderr":"","stdout":output}))
        self.assertTrue(probes_ok(probes,{"exit_code":0,"stderr":"","stdout":'[{"value":true}]'}))


class FreshCopyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.private = root / "judge"
        self.private.mkdir()
        self.task = root / "corpus" / "private/tasks/vi-099"
        self.base = self.task / "base"
        self.base.mkdir(parents=True)
        (self.base / "sample.js").write_bytes(b"fixture")
        meta = {"case":"vi-099","image":IMAGE,"test_argv":["node", "--test"],
                "editable":["sample.js"],"dependencies":None,"base_sha256":tree_hash(self.base)}
        (self.task / "judge.json").write_bytes(canonical(meta))
        cases = {"vi-099":{"judge_sha256":digest(canonical(meta)), "runner":{}, "visible":"hash"}}
        pins = {"cases":cases,"bridge":digest(Path(__file__).with_name("bridge.mjs").read_bytes())}
        (self.private / "pins.json").write_bytes(canonical(pins))
        self.judge = Judge(root / "corpus",self.private,digest(canonical(pins)))

    def test_hash_before_execution(self):
        with replace(__package__+".launch") as launch:
            result = self.judge.grade("vi-099",{"sample.js":"new"}, patch_sha256({}))
            self.assertEqual(result["reason"],"hash")
            launch.assert_not_called()
        self.assertFalse(result["ok"])

    def test_pinned_runner(self):
        (self.task / "judge.json").write_bytes(b"{}")
        with replace(__package__+".launch") as launch:
            self.assertEqual(self.judge.visible("vi-099",{})["reason"],"integrity")
            launch.assert_not_called()

    def test_modified_base(self):
        (self.base / "other.js").write_bytes(b"unexpected")
        with replace(__package__+".launch") as launch:
            self.assertEqual(self.judge.visible("vi-099",{})["reason"],"integrity")
            launch.assert_not_called()

    def test_visible_is_redacted_and_does_not_open_hidden(self):
        sample = {"exit_code":0,"stdout":"untrusted text","stderr":"private path"}
        with replace(__package__+".launch",return_value=sample), \
             replace(__package__+".runner_ok",return_value=True), \
             replace.object(self.judge,"_examples",return_value=dict(sample,ok=False)) as examples:
            result = self.judge.visible("vi-099",{})
        self.assertEqual([call.args[0] for call in examples.call_args_list],["visible"])
        self.assertEqual(result["stdout"],"runner=pass; example=fail")
        self.assertNotIn("untrusted",str(result))
        self.assertNotIn("private",str(result))
        self.assertNotIn("record",result)
