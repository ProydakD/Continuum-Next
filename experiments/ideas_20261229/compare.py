"""Стоимость полного чтения после recall. Записывает только во временные профили."""
import argparse
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from continuum_next.compact import expand_context
from continuum_next.embeddings import EncoderError
from continuum_next.ledger import canonical
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project
from experiments.memory_workflows_20261229 import incidents
from tools.benchmark_search import _record, source_rank

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


def size(reply):
    return len(canonical(reply).encode())


def questions(root, name):
    sample = json.loads((EXAMPLES / (name + ".json")).read_bytes())
    folder = root / name
    folder.mkdir()
    store = ProjectStore(resolve_project(folder, root / "home"))
    for source, title, note in sample["tasks"]:
        if name == "search-cases":
            _record(store, source, title, note, store.scope)
        else:
            task = store.create_task(title, note, "Review", store.scope)["id"]
            store.claim_task(task, store.scope, expected_revision=1)
            store.finish_task(task, "Done", store.scope, expected_revision=2, entries=[
                dict(kind="claim", id="policy", text="Decision recorded"),
                dict(kind="evidence", id="proof", source=source, claim="policy",
                     stance="supports", text="Internal memo"),
            ])
    return store, sample["queries"]


def context_pages(store, query, target, page, limit):
    while page:
        reply = store.context(query, store.scope, for_use=True, semantic=True, page=page,
                              limit=limit, fit_compact=limit == 20, **target)
        yield reply
        page = reply["next_page"]


def measure(store, query, target, limit, baseline, source=None):
    before = store.audit(store.scope)
    first = store.recall(query, limit=limit, **target)
    current = first["current"]
    previous = store.context(query, store.scope, for_use=True, semantic=True, limit=limit,
                             max_bytes=12288, **target)
    assert {k: v for k, v in current.items() if k != "next_page"} == previous
    previous_size = size({**first, "current": previous})
    assert size(first) <= 24576
    head = current["matches"]
    expected = store.context(query, store.scope, semantic=True, for_use=True, limit=20,
                             max_bytes=262144, full_scan=True, **target)
    assert not expected["omitted_tasks"]
    cards = expected["matches"]
    assert head == cards[:len(head)]
    stats = Counter(queries=1, first_bytes=previous_size, sent_bytes=size(first))
    if source and source_rank(cards, source) and not source_rank(head, source):
        stats["target_later"] += 1
    if current["omitted_tasks"]:
        stats["continued"] += 1
        stats["duplicates"] += len(head)
        for label, count in (("same", limit), ("wide", 20)):
            restart = list(context_pages(store, query, target, "first", count))
            assert [c for p in restart for c in expand_context(p)["matches"]] == cards
            stats[label + "_old"] += previous_size + sum(map(size, restart))
            stats[label + "_old_calls"] += 1 + len(restart)
            if not baseline:
                tail = list(context_pages(store, query, target, current["next_page"], count))
                assert head + [c for p in tail for c in expand_context(p)["matches"]] == cards
                assert all(size(p) <= 24576 for p in tail)
                stats[label + "_new"] += size(first) + sum(map(size, tail))
                stats[label + "_new_calls"] += 1 + len(tail)
    else:
        assert current.get("next_page") is None
        assert first["current"] == previous
    assert store.audit(store.scope) == before
    return stats


def audit_corrections(root, baseline):
    content = incidents.INCIDENTS.read_bytes()
    store = incidents.profile(root, incidents.INCIDENTS.name, content)
    mistakes, fixes = incidents.notes(content)
    saved = [store.remember(**note) for note in mistakes]
    for old, note in zip(saved, mistakes, strict=True):
        store.correct_note(old["task_id"], expected_revision=old["revision"],
                           reason=incidents.REASON, **fixes[note["title"]])
    # Точное имя с расширением ищется без модели даже при наличии encoder_dir.
    query = incidents.INCIDENTS.stem
    stats = measure(store, query, incidents.TARGET, 5, baseline)
    reader = ProjectStore(store.project, strict=True, encoder_dir=root / "absent")
    reply = reader.recall(query, **incidents.TARGET)
    assert reply["encoder_warning"]
    cards = reply["current"]["matches"].copy()
    try:
        next(context_pages(reader, query, incidents.TARGET, "first", 20))
    except EncoderError:
        stats["context_requires_model"] += 1
    else:
        raise AssertionError("Expected the configured model to be unavailable")
    if not baseline:
        while reply["current"]["omitted_tasks"]:
            reply = reader.recall(query, page=reply["current"]["next_page"], **incidents.TARGET)
            assert reply["encoder_warning"] and size(reply) <= 24576
            cards.extend(reply["current"]["matches"])
        reference = store.context(query, store.scope, semantic=True, for_use=True, limit=20,
                                  full_scan=True, **incidents.TARGET)
        assert not reference["omitted_tasks"] and reference["matches"] == cards
        assert len(set(c["task_id"] for c in cards)) == 19
        claims = [c["claims"][0] for c in cards]
        assert Counter(c["action"] for c in claims) == {"use": 5, "exclude": 14}
        assert sorted(c["text"] for c in claims if c["action"] == "use") == sorted(
            note["text"] for note in fixes.values())
    stats["fallback_cards"] = len(cards)
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true", help="проверить исходную версию 2.9.0")
    args = parser.parse_args()
    with TemporaryDirectory() as work:
        root = Path(work).resolve()
        panels = [questions(root, name) for name in ("search-cases", "search-transfer")]
        for limit in (5, 3, 1):
            totals = Counter()
            for store, queries in panels:
                for query, source in queries:
                    totals.update(measure(store, query, {}, limit, args.baseline, source))
            print("search", limit, json.dumps(totals, sort_keys=True))
        print("corrections", json.dumps(audit_corrections(root, args.baseline), sort_keys=True))


if __name__ == "__main__":
    main()
