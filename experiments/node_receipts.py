"""Сравнение представлений одного node --test и квитанции по его коду. Только заданные здесь программы."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile

from continuum_next import Store
from continuum_next.receipts import _junit
from continuum_next.suggestions import suggest

CASES = {
    "pass": "test('alpha',()=>{});",
    "fail": "test('alpha',()=>{throw Error('assert')});",
    "after": "describe('suite',()=>{after(()=>{throw Error('hook')});it('alpha',()=>{});});",
    "timeout": "test('a',{timeout:10},async()=>new Promise(r=>setTimeout(r,80)));test.skip('b',()=>{});",
    "before_each": ("require('node:test').beforeEach(()=>{throw Error('bench unavailable')});"
                    "test('a',()=>{});test.skip('b',()=>{});"),
    "after_each": "require('node:test').afterEach(()=>{throw Error('hook')});test('a',()=>{});",
    "before": "describe('suite',()=>{before(()=>{throw Error('hook')});it('alpha',()=>{});});",
    "todo": "test.todo('alpha',()=>{throw Error('todo')});",
    "skip": "test.skip('alpha',()=>{});",
    "empty": "describe('suite',()=>{});",
    "nested": "describe('suite',()=>describe('subs',()=>{it('a',()=>{});it('b',()=>{});}));",
    "log": "test('alpha',()=>console.log('1 failed download'));",
    "nested_fail": "describe('S',()=>describe('I',()=>{it('a',()=>{throw Error()});it('b',()=>{throw Error()});}));",
    "suite_todo": "describe('S',()=>{it.todo('T',()=>{throw Error()});it('P',()=>{});});",
    "mixed_empty": "describe('empty',()=>{});test('x',()=>{});",
    "nested_test": "test('parent',async t=>{await t.test('t',()=>{});});",
    "empty_file": "",
    "mixed": "test.skip('ignored',()=>{});test('bad',()=>{throw Error('assert')});",
}


EXPECTED = {
    "pass": "passed", "fail": "failed", "after": "unavailable", "before": "cancelled",
    "todo": "skipped", "skip": "skipped", "empty": "unavailable", "nested": "passed",
    "log": "passed", "mixed": "failed", "nested_fail": "failed", "suite_todo": "skipped",
    "timeout": "cancelled", "before_each": "unavailable", "after_each": "unavailable",
    "mixed_empty": "rejected", "nested_test": "rejected", "empty_file": "passed",
}


def run_node(folder, script):
    test = folder / "fixture.test.cjs"
    test.write_text("const {test,it,describe,before,after} = require('node:test');" + script, encoding="utf-8")
    args = ["node", "--test"]
    for name in ("tap", "spec", "junit"):
        args += ["--test-reporter=" + name, "--test-reporter-destination=" + name]
    return subprocess.run([*args, test.name], cwd=folder, capture_output=True, timeout=20).returncode


def node_receipt(path, code):
    result = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-m", "continuum_next", "--json", "receipt",
         "--kind", "test", "--job", "unit", "--commit", "a" * 40, "--conditions", "local",
         "--junit", str(path), "--node-junit", "--exit-code", str(code)],
        capture_output=True, timeout=30)
    if result.returncode == 2 and b"ValueError:" in result.stderr and not result.stdout:
        return "rejected"
    result.check_returncode()
    return json.loads(result.stdout)["status"]


def evaluate(folder):
    store = Store(folder / "jobs.db")
    key = store.create_task("CI", "compare", "check", version="app")["id"]
    anchor = store.audit()
    rows = {}
    for case, script in CASES.items():
        work = folder / case
        work.mkdir()
        row = rows[case] = {"exit": run_node(work, script)}
        for name in ("tap", "spec"):
            text = (work / name).read_text(encoding="utf-8")
            preview = suggest(store, key, [dict(source="ci", project_version="app", conditions="local",
                                                seconds=1, cost=0, check="unit", output=text)])
            row[name] = (preview["candidates"][0]["type"] if preview["candidates"]
                         else preview["skipped"][0]["reason"])
        try:
            row["junit"] = _junit(work / "junit")["status"]
        except ValueError:
            row["junit"] = "rejected"
        row["node_receipt"] = node_receipt(work / "junit", row["exit"])
    assert store.audit() == anchor
    return rows


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        outcomes = evaluate(Path(work))
        print(json.dumps(outcomes, sort_keys=True))
        for key in ("before_each", "after_each"):
            if any(outcomes[key][name] != "attempt" for name in ("tap", "spec")):
                raise SystemExit("Node hook mismatch")
        if {key: row["node_receipt"] for key, row in outcomes.items()} != EXPECTED:
            raise SystemExit("Node receipt mismatch")
