"""Сверить точные планы с полным перебором и историей выпусков шести проектов."""
import argparse
from collections import Counter
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from continuum_next import Store
from continuum_next.ledger import canonical
from continuum_next.recheck import _bundle
from experiments.cn_experience.graphs import exhaustive
from experiments.memory_evolution_20261229 import compare as toml_series
from experiments.memory_value_20261229 import compare as json_series


def small_graphs():
    rng = Random(20261229)
    for _ in range(1000):
        ids = list("abcdefgh")
        rng.shuffle(ids)
        split = rng.randint(1, 7)
        cases = []
        for pool in (ids[:split], ids[split:]):
            for _ in range(rng.randint(1, 5)):
                groups = [frozenset(rng.sample(pool, rng.randint(1, len(pool))))
                          for _ in range(rng.randint(1, 3))]
                cases.extend([groups] * rng.randint(1, 3))
        cases.append([frozenset(), frozenset(ids)])
        budget = rng.randrange(9)
        expected = exhaustive(cases, budget)
        plan = _bundle(cases, budget)
        assert (plan["check_ids"], plan["would_clear"]) == expected, (cases, budget, plan)
        assert plan["manual"] == 1 and plan["total"] == len(cases)
    print("graphs", 1000, flush=True)


def plan_or_refusal(operation, baseline):
    try:
        return operation()
    except ValueError as exc:
        if not baseline or "too many combinations" not in str(exc):
            raise
        return None


def pairs(baseline):
    cases = [[frozenset(a), frozenset(b)] for a, b in zip("abcdefgh", "ijklmnop")] * 3
    assert _bundle(cases, 8)["would_clear"] == 12
    cases.append([frozenset("x")])
    # Приоритет по last_count, затем affected_count и ID.
    prefix = "xabcdefg"
    greedy = sum(all(group.intersection(prefix) for group in case) for case in cases)
    assert greedy == 1
    assert _bundle(cases, 7)["would_clear"] == 10
    plan = plan_or_refusal(lambda: _bundle(cases, 8), baseline)
    if plan:
        assert plan["would_clear"] == 12 and plan["check_ids"] == list("abcdijkl")
    print("pairs", "first_eight", greedy, "exact", plan, flush=True)


def corpora(fetch):
    directory = Path(".work/memory-value-20261229")
    if fetch:
        directory.mkdir(parents=True, exist_ok=True)
    for repo in json_series.PROJECTS:
        files = list(json_series.releases(repo, directory, fetch))
        yield repo, json_series.CORPUS_SHA256[repo], "package.json", files, json_series.fields
    for repo, (filename, _) in toml_series.CORPUS.items():
        files = toml_series.releases(repo, fetch)
        yield repo, toml_series.CORPUS_SHA256[repo], filename, files, toml_series.fields


def source(filename, index, key):
    spec = dict(path=filename, source=f"field{index}", conditions="local")
    if filename == "package.json":
        pointer = "".join("/" + part.replace("~", "~0").replace("/", "~1") for part in key)
        return dict(spec, kind="json_pointer", pointer=pointer)
    return dict(spec, kind="toml_key", key=list(key))


def prepare(root, filename, before, keys):
    (root / filename).write_bytes(before)
    sources = [source(filename, i, key) for i, key in enumerate(keys)]
    watch = root / "watch.json"
    watch.write_bytes(canonical(dict(workspace="lab", sources=sources)).encode())
    store = Store(root / "test.db", watch=watch, strict=True)
    signals = store.scan()["signals"]
    for start in range(0, len(keys), 16):
        task = store.create_task("Manifest", "Check", "Read", version="before", complete_basis=True)["id"]
        store.claim_task(task, expected_revision=1)
        entries, conclusions = [], []
        for signal in signals[start:start + 16]:
            key = signal["source"]
            conclusions.append(key)
            entries.extend([
                dict(kind="claim", id=key, text="Declared value"),
                dict(kind="evidence", id="read." + key, claim=key, source=key, conditions="local",
                     stance="supports", text="Read value", **signal["observed"]),
            ])
        store.finish_task(task, "Checked", expected_revision=2, entries=entries, conclusions=conclusions)
    return store


def transition(root, filename, before, after, old, new, baseline):
    store = prepare(root, filename, before, list(old))
    initial = store.audit()
    (root / filename).write_bytes(after)
    changed = {f"field{i}" for i, key in enumerate(old) if old[key] != new.get(key)}
    target = dict(conditions="local", version="after")
    checks = store.recheck_plan(**target)["checks"]
    assert {check["source"] for check in checks} == changed
    ids = sorted(check["id"] for check in checks)
    assert len(ids) == len(changed)
    results = Counter(transitions=1, changed=len(changed))
    for k in range(9):
        plan = plan_or_refusal(lambda: store.recheck_plan(**target, max_checks=k), baseline)
        if plan is None:
            results["refusals"] += 1
            results[f"k{k}"] += 1
            continue
        assert plan["checks"] == checks
        assert plan["bundle"] == dict(max_checks=k, method="exact", check_ids=ids[:k],
                                      would_clear=min(k, len(ids)), total=len(ids), manual=0)
        results["solved"] += 1
    assert store.audit() == initial
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true", help="учесть отказы исходной версии")
    parser.add_argument("--fetch", action="store_true", help="загрузить отсутствующие манифесты с GitHub")
    args = parser.parse_args()
    if not __debug__:
        parser.error("требуются включённые проверки assert")
    pairs(args.baseline)
    small_graphs()
    total = Counter()
    for repo, expected, filename, files, fields in corpora(args.fetch):
        digest = sha256(b"".join(sha256(raw).digest() for raw in files)).hexdigest()
        assert digest == expected, (repo, digest)
        records = [fields(raw) if filename == "package.json" else fields(filename, raw) for raw in files]
        counts = Counter()
        for (before, old), (after, new) in pairwise(zip(files, records, strict=True)):
            with TemporaryDirectory() as work:
                counts.update(transition(Path(work), filename, before, after, old, new, args.baseline))
        total.update(counts)
        print(repo, dict(counts), flush=True)
    assert total["transitions"] == 44 and total["solved"] + total["refusals"] == 396
    print("total", dict(total))


if __name__ == "__main__":
    main()
