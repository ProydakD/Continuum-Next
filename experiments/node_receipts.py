"""Сравнение трёх представлений одного node --test. Только заданные здесь программы."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile

from continuum_next import Store
from continuum_next.receipts import _junit
from continuum_next.suggestions import suggest

CASES = {
    "pass": "test('alpha',()=>{});",
    "fail": "test('alpha',()=>{throw Error('assert')});",
    "after": "describe('suite',()=>{after(()=>{throw Error('hook')});it('alpha',()=>{});});",
    "before": "describe('suite',()=>{before(()=>{throw Error('hook')});it('alpha',()=>{});});",
    "todo": "test.todo('alpha',()=>{throw Error('todo')});",
    "skip": "test.skip('alpha',()=>{});",
    "empty": "describe('suite',()=>{});",
    "nested": "describe('suite',()=>describe('subs',()=>{it('a',()=>{});it('b',()=>{});}));",
    "log": "test('alpha',()=>console.log('1 failed download'));",
    "mixed": "test.skip('ignored',()=>{});test('bad',()=>{throw Error('assert')});",
}


def run_node(folder, script):
    test = folder / "fixture.test.cjs"
    test.write_text("const {test,it,describe,before,after} = require('node:test');" + script, encoding="utf-8")
    args = ["node", "--test"]
    for name in ("tap", "spec", "junit"):
        args += ["--test-reporter=" + name, "--test-reporter-destination=" + name]
    return subprocess.run([*args, test.name], cwd=folder, capture_output=True, timeout=20).returncode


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
    assert store.audit() == anchor
    return rows


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        print(json.dumps(evaluate(Path(work)), sort_keys=True))
