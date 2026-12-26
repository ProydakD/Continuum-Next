"""Контроль проводки на реальных задачах. Не попытка модели и не самостоятельный патч."""

import argparse
import json
from pathlib import Path
import time

from ..js_judge.visible import visible
from ..transport import digest, sha256
from .__main__ import CORPUS_SHA, write
from .controller import Controller
from .projection import public_tree, require


def exercise(tree, run_test):
    name = min(path for path in tree if path.endswith(".js"))
    handler = Controller(tree, run_test)
    source = handler.execute({"tool": "read", "path": name})
    # Заведомо косметическая правка. Не записывать содержимое исходника в лог.
    patch_sha = handler.execute({"tool": "edit", "path": name, "text": source + "\n"})
    started = time.perf_counter_ns()
    verdict = handler.execute({"tool": "test"})
    elapsed = time.perf_counter_ns() - started
    submitted = handler.execute({"tool": "submit"})
    try:
        handler.execute({"tool": "submit"})
    except ValueError as exc:
        require(str(exc) == "attempt already sealed", "unexpected error")
    else:
        raise AssertionError("duplicate submission accepted")
    require(submitted == patch_sha == handler.result()["patch_sha256"], "submission drift")
    require(verdict is False and handler.proof is None, "cosmetic change unexpectedly passed")
    return dict(first_read_sha256=digest(name), patch_sha256=patch_sha, visible=verdict,
                cost_ns=elapsed, status="submitted", rejected_duplicate=True,
                proof=False, hidden=None, model=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    args = parser.parse_args()
    data = args.index.read_bytes()
    require(sha256(data) == CORPUS_SHA, "IV/1 corpus changed")
    cases = json.loads(data)["cases"]
    args.out.mkdir(parents=True, exist_ok=False)
    assignments = [dict(project=t["project"], case=t["case"], snapshot=t["snapshot"],
                        arm="mock-lf", repeat=0) for t in cases]
    write(args.out / "assignments.jsonl", assignments)
    rows = []
    for item, task in zip(assignments, cases, strict=True):
        tree = public_tree(args.index, task)
        checked = exercise(tree, lambda patch: visible(args.index.parent, task["case"], patch))
        rows.append(dict(item, **checked))
    write(args.out / "negative.jsonl", rows)
    print("IV mock rejected", len(rows), "cosmetic changes; no model, no hidden tests")


if __name__ == "__main__":
    main()
