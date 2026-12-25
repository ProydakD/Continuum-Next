"""Проверка реестра без импорта исходников и без запуска кода JS."""

from collections import Counter
from itertools import combinations
import json
from pathlib import Path
import re

from . import check_registry, sha256, tree_hash


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _require(condition, label):
    if not condition:
        raise ValueError(label)


def _file_hash(path):
    return sha256(path.read_bytes())


def signatures(files: dict[str, str], editable: list[str]) -> tuple[set, set]:
    """Два грубых экрана дубликатов; не заменяют просмотр происхождения."""
    source = "\n".join(files[path] for path in editable)
    tokens = re.findall(r"\w+|[^\s\w]", re.sub(r"/\*.*?\*/|//[^\n]*", "", source, flags=re.S))
    masked = [re.sub(r"^[A-Za-z_$]\w*$", "ID", word) for word in tokens]

    def shingles(words):
        return {tuple(words[i:i + 7]) for i in range(len(words) - 6)}

    return shingles(tokens), shingles(masked)


def similarities(tasks):
    sets = {case: signatures(row["files"], row["editable"]) for case, row in tasks.items()}
    for a, b in combinations(sorted(sets), 2):
        values = [round(len(x & y) / len(x | y), 6) if x | y else None for x, y in zip(sets[a], sets[b])]
        yield {"a": a, "b": b, "literal": values[0], "masked": values[1]}


def check_selection(document, index):
    items = document["records"]
    _require(len({r["source"] for r in items}) == len(items), "duplicate source")
    groups = {r["family"] for r in items if r["family"]}
    reasons = Counter(r["reason"] for r in items)
    retained = [(r["case"], r["family"]) for r in items if r["reason"] == "retained"]
    _require(sorted(retained) == sorted((r["case"], r["family"]) for r in index), "selection mismatch")
    _require(all((r["family"] is None) == (r["reason"] == "unavailable") for r in items), "group mismatch")
    accessible = len(items) - reasons["unavailable"]
    expected = {
        "urls": len(items),
        "unavailable": reasons["unavailable"],
        "verified_repositories": accessible,
        "screened_groups": len(groups),
        "retained": len(retained),
        "excluded_groups": len(groups) - len(set(g for _, g in retained)),
        "excluded_repositories": accessible - len(retained),
        "counts_by_repository": dict(reasons),
    }
    _require(document["summary"] == expected, "screening denominators")
    return expected


def _local_check(private, index, proof):
    task_dir = private / "tasks" / index["case"]
    for name in ("judge", "task"):
        _require(_file_hash(task_dir / (name + ".json")) == index[name + "_sha256"], name)
    task = _read(task_dir / "task.json")
    judge = _read(task_dir / "judge.json")
    _require(all(task[k] == index[k] for k in ("case", "family", "split")), "task identity")
    _require(judge["case"] == task["case"], "judge identity")
    _require(task["test_argv"] == judge["test_argv"] and task["editable"] == judge["editable"], "rights")
    _require(set(task["editable"]) <= set(task["files"]), "invisible edit")
    for role in ("base", "ref"):
        _require(tree_hash(task_dir / role) == judge[role + "_sha256"] == proof[role + "_sha256"], role)
    if judge["dependencies"]:
        deps = (private / judge["dependencies"]).resolve()
        _require(deps.is_relative_to((private / "deps").resolve()) and deps.name == "node_modules", "deps path")
        _require(tree_hash(deps) == judge["dependencies_sha256"] == proof["dependencies_sha256"], "dependencies")
        lock = _file_hash(deps.parent / "package-lock.json")
        _require(lock == judge["runner_lock_sha256"] == proof["runner_lock_sha256"], "lock")
    _require(_file_hash(task_dir / "source.patch") == proof["source_patch_sha256"], "patch")
    provenance = _read(task_dir / "provenance.json")
    _require(_file_hash(task_dir / "provenance.json") == proof["provenance_sha256"], "provenance")
    _require(provenance["runner"] == judge, "runner")
    _require(provenance["public_tests_sha256"] == proof["public_tests_sha256"], "suite")
    issue = provenance["issue"]
    _require(issue["edited_badges_before_first_comment"] == 0, "source edit marker")
    _require(issue["createdAt"] < provenance["integration"], "issue time")
    history = task["history"]
    _require(len(history) == proof["events"] == len(provenance["history"]), "prefix length")
    timeline = [event["at"] for event in history]
    _require(timeline and max(timeline) < issue["createdAt"] and timeline == sorted(timeline), "prefix order")
    for event, previous in zip(history, provenance["history"], strict=True):
        _require(event["at"] == previous["at"] and event["evidence"] == previous["delta_sha256"], "prefix evidence")
    for suffix in ("base", "ref", "prefix"):
        log = private / "logs" / (index["case"] + "-" + suffix + ".json")
        _require(_file_hash(log) == proof["receipts"][suffix], "local receipt")
    return task


def audit(results: Path, private: Path | None = None) -> dict:
    """Без private доступны только манифесты, их внутренние связи и dev (если поставлен)."""
    index = _read(results / "index.json")
    check_registry(index)
    selection = check_selection(_read(results / "selection.json"), index)
    ledger = _read(results / "receipts.json")
    _require(ledger["index_sha256"] == _file_hash(results / "index.json"), "index digest")
    _require(ledger["selection_sha256"] == _file_hash(results / "selection.json"), "selection digest")
    _require(ledger["criteria_sha256"] == _file_hash(results / "criteria.md"), "criteria digest")
    _require([r["case"] for r in ledger["tasks"]] == [r["case"] for r in index], "receipt order")
    splits = Counter()
    seen = set()
    tasks = {}
    events = 0
    delivered_dev = 0
    for assignment, proof in zip(index, ledger["tasks"], strict=True):
        key = assignment["case"]
        if assignment["family"] not in seen:
            splits[assignment["split"]] += 1
            seen.add(assignment["family"])
        _require(proof["base_sha256"] != proof["ref_sha256"], "unchanged source")
        _require(proof["events"] > 0, "history missing")
        events += proof["events"]
        _require(all(proof["exits"][k] == 0 for k in ("base", "ref", "prefix")), "failed local replay")
        _require(proof["prefix_confirmed"] is True, "prefix not confirmed")
        _require(proof["public_passed"] > 0 and proof["public_pending"] >= 0, "invalid suite counts")
        dev = results / "dev" / key / "task.json"
        if dev.is_file():
            _require(assignment["split"] == "dev" and _file_hash(dev) == assignment["task_sha256"], "dev disclosure")
            delivered_dev += 1
        if private is not None:
            tasks[key] = _local_check(private, assignment, proof)
    if private is not None:
        for name in ("selection", "registry"):
            _require(_file_hash(private / (name + ".json")) == ledger["local_" + name + "_sha256"], "local register changed")
        _require(list(similarities(tasks)) == ledger["similarity"], "fingerprints changed")
    return {
        "families": dict(splits),
        "tasks": len(index),
        "prefix_events": events,
        "screened_groups": selection["screened_groups"],
        "dev_files_checked": delivered_dev,
        "private_tasks_checked": len(tasks),
    }
