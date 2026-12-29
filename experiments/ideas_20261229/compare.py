"""Стоимость полного чтения после recall. Записывает только во временные профили."""
import argparse
from collections import Counter
from dataclasses import replace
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


def questions(root, name, encoder_dir=None):
    sample = json.loads((EXAMPLES / (name + ".json")).read_bytes())
    folder = root / name
    folder.mkdir()
    store = ProjectStore(resolve_project(folder, root / "home"), encoder_dir=encoder_dir)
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
    if encoder_dir is not None:
        index = store.rebuild_index(store.scope)
        assert index["encoder"]["vectors"] == len(sample["tasks"])
        print(name, "encoder", index["encoder"])
    return store, sample["queries"]


def context_pages(store, query, target, page, limit, *, full_scan=False):
    while page:
        reply = store.context(query, store.scope, for_use=True, semantic=True, page=page,
                              limit=limit, fit_compact=limit == 20 and not full_scan, full_scan=full_scan,
                              max_bytes=262144 if full_scan else 24576, **target)
        yield reply
        page = reply["next_page"]


def measure(store, query, target, limit, baseline):
    before = store.audit(store.scope)
    original = store.recall(query, limit=limit, **target)
    first = original if baseline else store.recall(query, limit=limit, page="first", **target)
    current = first["current"]
    previous = store.context(query, store.scope, for_use=True, semantic=True, limit=limit,
                             max_bytes=12288, **target)
    assert {k: v for k, v in current.items() if k != "next_page"} == previous
    assert previous == original["current"]
    previous_size = size(original)
    assert size(first) <= 24576
    head = current["matches"]
    reference = context_pages(store, query, target, "first", 20, full_scan=True)
    cards = [card for reply in reference for card in reply["matches"]]
    assert len({c["task_id"] for c in cards}) == len(cards) == len(head) + current["omitted_tasks"]
    assert head == cards[:len(head)]
    stats = Counter(queries=1, first_bytes=previous_size, sent_bytes=size(first))
    if current["omitted_tasks"]:
        stats["continued"] += 1
        stats["cards_read"] += len(cards)
        stats["duplicates"] += len(head)
        if not baseline:
            reply = first
            collected = list(head)
            stats["recall_calls"] += 1
            stats["recall_bytes"] += size(first)
            while reply["current"]["next_page"]:
                reply = store.recall(query, limit=limit, page=reply["current"]["next_page"], **target)
                assert "history" not in reply and size(reply) <= 24576
                collected.extend(reply["current"]["matches"])
                stats["recall_calls"] += 1
                stats["recall_bytes"] += size(reply)
            assert collected == cards
        for label, count in (("same", limit), ("wide", 20)):
            restart = list(context_pages(store, query, target, "first", count))
            assert [c for p in restart for c in expand_context(p)["matches"]] == cards
            stats[label + "_old"] += previous_size + sum(map(size, restart))
            stats[label + "_old_calls"] += 1 + len(restart)
            if label == "wide":
                stats["direct_bytes"] += sum(map(size, restart))
                stats["direct_calls"] += len(restart)
            if not baseline:
                tail = list(context_pages(store, query, target, current["next_page"], count))
                assert head + [c for p in tail for c in expand_context(p)["matches"]] == cards
                assert all(size(p) <= 24576 for p in tail)
                stats[label + "_new"] += size(first) + sum(map(size, tail))
                stats[label + "_new_calls"] += 1 + len(tail)
    else:
        assert current.get("next_page") is None
    assert store.audit(store.scope) == before
    return stats, head, cards


def holdout(root, name, baseline):
    """Сверка с сохранёнными первыми пятёрками. Сторонний сервер и модель не запускаются."""
    from experiments.comparison import _publish, _read_plan, fingerprint

    folder = EXAMPLES.parent / "artifacts" / name
    plan = _read_plan(folder)
    saved = json.loads((folder / "retrieval.json").read_bytes())
    assert saved["plan"] == fingerprint(plan)
    project = root / name
    project.mkdir()
    store = ProjectStore(replace(resolve_project(project, root / "home"), workspace="demo"))
    by_task = {_publish(store, note): note["id"] for note in plan["notes"]}
    totals = Counter()
    for case in plan["cases"]:
        if case["split"] != "holdout":
            continue
        stats, head, cards = measure(store, case["query"], {}, 5, baseline)
        ids = [by_task[c["task_id"]] for c in cards]
        target = case["target"]
        for arm in ("palace", "continuum"):
            totals[arm + "_saved_top5"] += target in saved[arm]["rows"][case["id"]]["ids"]
        totals["current_top5"] += target in ids[:len(head)]
        totals["target_any_page"] += target in ids
        if target in ids[len(head):]:
            print(name, case["id"], "target rank", ids.index(target) + 1)
        totals.update(stats)
    return totals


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
    stats, _, _ = measure(store, query, incidents.TARGET, 5, baseline)
    reader = ProjectStore(store.project, strict=True, encoder_dir=root / "absent")
    options = {} if baseline else {"page": "first"}
    reply = reader.recall(query, **incidents.TARGET, **options)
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
    panel = parser.add_mutually_exclusive_group()
    panel.add_argument("--encoder-dir", type=Path, help="локальная модель для двух поисковых наборов")
    panel.add_argument("--holdout", action="store_true", help="вместо примеров взять архивные сравнения 01 и 02")
    args = parser.parse_args()
    with TemporaryDirectory() as work:
        root = Path(work).resolve()
        if args.holdout:
            for name in ("comparison-01", "comparison-02"):
                print(name, json.dumps(holdout(root, name, args.baseline), sort_keys=True))
            return
        panels = [questions(root, name, args.encoder_dir) for name in ("search-cases", "search-transfer")]
        for limit in (5, 3, 1):
            totals = Counter()
            for store, queries in panels:
                for query, source in queries:
                    stats, head, cards = measure(store, query, {}, limit, args.baseline)
                    if source_rank(cards, source) and not source_rank(head, source):
                        stats["target_later"] += 1
                    totals.update(stats)
            print("search", limit, json.dumps(totals, sort_keys=True))
        print("corrections", json.dumps(audit_corrections(root, args.baseline), sort_keys=True))


if __name__ == "__main__":
    main()
