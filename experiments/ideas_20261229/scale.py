"""Время поиска редких совпадений в большом временном журнале."""
import argparse
from pathlib import Path
import random
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from continuum_next.compact import expand_context
from continuum_next.ledger import Ledger, canonical
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project
from .compare import context_pages

QUERY = "quantity"


def profile(root):
    folder = root / "sample"
    folder.mkdir()
    store = ProjectStore(resolve_project(folder, root / "home"), actor="scale")
    # Только подготовку данных группируем в одну транзакцию.
    with store._tx(write=True) as conn:
        for i in range(10_000):
            title = QUERY if i < 6 else "shipment"
            payload = dict(title=f"{title} {i}", objective="check", next_step="review")
            store._append(conn, {}, Ledger(), store.scope, "created", payload)
    return store


def measure(store, baseline):
    expected = store.context(QUERY, store.scope, semantic=True, for_use=True, limit=20)["matches"]
    assert len(expected) == 6

    def restart(limit):
        first = store.recall(QUERY)
        pages = list(context_pages(store, QUERY, {}, "first", limit))
        return [first, *pages]

    def continued():
        first = store.recall(QUERY, page="first")
        return [first, store.recall(QUERY, page=first["current"]["next_page"])]

    methods = {
        "once": lambda: [store.recall(QUERY)],
        "restart_5": lambda: restart(5),
        "restart_20": lambda: restart(20),
        "direct_20": lambda: list(context_pages(store, QUERY, {}, "first", 20)),
    }
    if not baseline:
        methods["first"] = lambda: [store.recall(QUERY, page="first")]
        methods["continued"] = continued

    durations = {name: [] for name in methods}
    sizes = {}
    for trial in range(10):
        order = list(methods)
        random.Random(trial).shuffle(order)
        for name in order:
            start = perf_counter()
            replies = methods[name]()
            elapsed = (perf_counter() - start) * 1000
            if trial:
                durations[name].append(elapsed)
            if "current" in replies[0]:
                assert replies[0]["current"]["matches"] == expected[:5]
            if name in ("once", "first"):
                assert replies[0]["current"]["omitted_tasks"] == 1
            elif name == "continued":
                assert replies[1]["current"]["matches"] == expected[5:]
                assert replies[1]["current"]["next_page"] is None
            else:
                pages = [p for p in replies if "current" not in p]
                assert [card for p in pages for card in expand_context(p)["matches"]] == expected
            size = sum(len(canonical(p).encode()) for p in replies)
            if trial:
                assert sizes[name] == size
            else:
                sizes[name] = size
    for name in methods:
        print(name, round(median(durations[name]), 2), "ms", sizes[name], "bytes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true", help="выполнить только сценарии 2.9.0")
    args = parser.parse_args()
    with TemporaryDirectory() as work:
        measure(profile(Path(work).resolve()), args.baseline)
