"""Поиск по пересказу на аннотациях pytest, Ruff и pandas во временных проектах."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
from shutil import copyfile
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from continuum_next import embeddings
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project


DEPTH = Path(__file__).resolve().parents[1] / "continuum3_accumulation/CA3-1227/roles/depth"
CONDITIONS = "active registry batch"
SOURCE = "registry.jsonl"
UNRELATED = (
    "banana smoothie", "окрас кошки", "ferry schedules in the Baltic", "Neapolitan pizza dough",
    "rooftop solar panel installation", "migration routes of wild geese", "marathon recovery exercises",
    "car insurance premiums", "watering an indoor orchid", "how to tune a cello",
    "каникулы в горах", "сезон цветения тюльпанов",
)


def search(store, query, version):
    reply = store.recall(query, require_match=True, conditions=CONDITIONS, version=version)
    assert "encoder_warning" not in reply
    return reply["current"]["matches"]


def negatives(store, version):
    return sum(bool(search(store, query, version)) for query in UNRELATED)


def record_issues(store, project):
    cases = json.loads(Path(__file__).with_name(project + ".json").read_bytes())
    targets = {}
    for case in cases:
        title, query = case["title"], case["query"]
        words = set(re.findall("[a-z0-9]+", title.lower()))
        assert words.isdisjoint(re.findall("[a-z0-9]+", query.lower()))
        row = store.remember(title, f"{title} | issue tracker | {case['url']}", source=case["url"],
                             conditions=CONDITIONS, observation="Title recorded from the issue tracker.",
                             version="snapshot", project_version="v1")
        targets[query] = row["task_id"]
    return targets


def issues(root, encoder, project):
    folder = root / project
    folder.mkdir()
    store = ProjectStore(resolve_project(folder, root / "profile"), actor="study", encoder_dir=encoder)
    targets = record_issues(store, project)
    if encoder:
        store.rebuild_index(store.scope)
    hits = 0
    for query, target in targets.items():
        hits += any(c["task_id"] == target for c in search(store, query, "v1"))
    print(project, hits, "/", len(targets), "unrelated", negatives(store, "v1"), flush=True)


def populate(store, entries, stop, plan, ids):
    releases = sorted(map(int, plan["versions"]))
    for item in entries[len(ids):stop]:
        release = next(r for r in releases if r >= item["i"])
        version = plan["versions"][str(release)]
        text = (f"PJQ{item['number']:05d} | {item['title']} | registration {item['opened'][:10]} | "
                f"active @ {SOURCE} sha256 {version}")
        row = store.remember(item["title"], text, source=SOURCE, conditions=CONDITIONS,
                             observation="Active entry confirmed in the local intake register; not a resolution.",
                             sha256_hex=version, project_version=version)
        ids[item["i"]] = row["task_id"]


def measure(root, encoder):
    folder = root / "example"
    folder.mkdir()
    store = ProjectStore(resolve_project(folder, root / "profile"), actor="study", encoder_dir=encoder)
    plan = json.loads((DEPTH / "plan.json").read_bytes())
    entries = [json.loads(line) for line in (DEPTH / "entries.jsonl").read_bytes().splitlines()]
    ids = {}
    totals = Counter()
    reads = []
    reindex_seconds = 0
    for stop in sorted(map(int, plan["blocks"])):
        populate(store, entries, stop, plan, ids)
        version = plan["versions"][str(stop)]
        counts = Counter()
        start = perf_counter()
        if encoder:
            store.rebuild_index(store.scope)
        elapsed = perf_counter() - start
        reindex_seconds += elapsed
        for probe in plan["blocks"][str(stop)]:
            start = perf_counter()
            cards = search(store, probe["query"], version)
            reads.append((perf_counter() - start) * 1000)
            kind = probe["kind"]
            counts[kind + "_empty"] += not cards
            for card in cards:
                claim, = card["claims"]
                active = card["version"] == version
                assert claim["action"] == ("use" if active else "recheck")
                assert ("text" in claim) == active
                if card["task_id"] == ids[probe["i"]]:
                    counts[kind] += 1
                    assert active == probe["active"]
                    counts[kind + "_usable"] += probe["active"]
        print(stop, dict(counts), "reindex seconds", round(elapsed, 3), flush=True)
        totals.update(counts)
    print("pytest", dict(totals), "unrelated", negatives(store, version))
    print("median read ms", round(median(reads), 2), "reindex seconds", round(reindex_seconds, 2))
    if encoder:
        with store._tx() as db:
            print("vector bytes", db.execute("SELECT sum(length(vector)) FROM search_vectors").fetchone()[0])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoder-dir", type=Path)
    parser.add_argument("--profile", choices=("default", "single", "split"), default="default")
    args = parser.parse_args()
    if args.profile != "default" and not args.encoder_dir:
        parser.error("calibration requires --encoder-dir")
    with TemporaryDirectory() as work:
        root = Path(work).resolve()
        encoder = None
        if args.encoder_dir:
            encoder = root / "model"
            encoder.mkdir()
            for name in ("model.onnx", "tokenizer.json"):
                copyfile(args.encoder_dir / name, encoder / name)
            if args.profile != "default":
                policy = dict(fingerprint=embeddings.load(encoder).fingerprint, min_cosine=0.30)
                if args.profile == "split":
                    policy["min_cosine_cyrillic"] = 0.67
                (encoder / "retrieval.json").write_text(json.dumps(policy), encoding="utf-8")
        issues(root, encoder, "ruff")
        issues(root, encoder, "pandas")
        measure(root, encoder)
