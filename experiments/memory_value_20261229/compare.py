"""Проверка применимости фактов по последовательным выпускам трёх проектов."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from urllib.request import urlopen

from continuum_next import Store
from continuum_next.ledger import canonical


PROJECTS = {
    "eslint/eslint": ("v9", 10, "package.json"),
    "prettier/prettier": ("3", 7, "package.json"),
    "vitejs/vite": ("v5", 5, "packages/vite/package.json"),
}
CORPUS_SHA256 = {
    "eslint/eslint": "e7aa186454e4046b27522c41bb4ef0d83e3e5efdc1c599723fe94205cc7bf886",
    "prettier/prettier": "a78291a886e040e428ccef2dab7cde61ef7648ce2a512520455bc009e81a1e7a",
    "vitejs/vite": "a4fd079c3022e23d2ae99cdc67f82c788e16fef8a9bebdf86048690493ce3cb9",
}


def releases(repo, directory, fetch):
    prefix, count, path = PROJECTS[repo]
    for minor in range(count):
        tag = f"{prefix}.{minor}.0"
        local = directory / f"{repo.split('/')[1]}-{tag}.json"
        if fetch and not local.exists():
            url = f"https://raw.githubusercontent.com/{repo}/{tag}/{path}"
            with urlopen(url, timeout=20) as response:
                body = response.read()
            json.loads(body)
            local.write_bytes(body)
        yield local.read_bytes()


def fields(raw):
    doc = json.loads(raw)
    values = {("version",): doc["version"], ("engines", "node"): doc.get("engines", {}).get("node")}
    for group in ("scripts", "dependencies"):
        for key, value in doc.get(group, {}).items():
            values[group, key] = value
    return {path: value for path, value in values.items() if isinstance(value, str)}


def read_actions(root, kind, before, after, keys):
    path = root / "package.json"
    path.write_bytes(before)
    spec = dict(kind=kind, path=path.name, conditions="local", source="package")
    sources = [spec]
    if kind == "json_pointer":
        sources = []
        for index, key in enumerate(keys):
            pointer = "".join("/" + part.replace("~", "~0").replace("/", "~1") for part in key)
            sources.append(dict(spec, source=f"field{index}", pointer=pointer))
    profile = root / "watch.json"
    profile.write_bytes(canonical(dict(workspace="lab", sources=sources)).encode())
    store = Store(root / "test.db", watch=profile, actor="reader", strict=True)
    signals = store.scan()["signals"]
    tasks = []
    for start in range(0, len(keys), 16):
        task = store.create_task("Package", "Check", "Read", version="before", complete_basis=True)["id"]
        store.claim_task(task, expected_revision=1)
        ids, entries = {}, []
        for index in range(start, min(start + 16, len(keys))):
            signal = signals[0 if kind == "file" else index]
            name = f"fact{index}"
            ids[name] = keys[index]
            entries.extend([
                dict(kind="claim", id=name, text=f"Value of {keys[index]}"),
                dict(kind="evidence", id=f"sample{index}", claim=name, text="Observed value",
                     stance="supports", source=signal["source"], conditions="local", **signal["observed"]),
            ])
        store.finish_task(task, "Checked", expected_revision=2, entries=entries, conclusions=list(ids))
        tasks.append((task, ids))
    path.write_bytes(after)
    usable = set()
    start_time = perf_counter()
    for task, ids in tasks:
        result = store.context(task_id=task, version="after", conditions="local", for_use=True,
                               limit=1, max_bytes=65536)
        card, = result["matches"]
        if card["task_id"] != task or card["truncated"] or {row["id"] for row in card["claims"]} != ids.keys():
            raise AssertionError("incomplete result")
        for row in card["claims"]:
            if row["action"] == "use":
                usable.add(ids[row["id"]])
            elif row["action"] != "recheck":
                raise AssertionError(row["action"])
    return usable, (perf_counter() - start_time) * 1000, profile.stat().st_size


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="скачать недостающие package.json с GitHub")
    parser.add_argument("--baseline", action="store_true", help="измерить только file")
    args = parser.parse_args()
    directory = Path(".work/memory-value-20261229")
    directory.mkdir(parents=True, exist_ok=True)
    for repo in PROJECTS:
        corpus = list(releases(repo, directory, args.fetch))
        digest = sha256(b"".join(sha256(raw).digest() for raw in corpus)).hexdigest()
        if digest != CORPUS_SHA256[repo]:
            raise ValueError(f"{repo}: corpus changed, got {digest}")
        print(repo, len(corpus), digest, flush=True)
        baseline = None
        for kind in (["file"] if args.baseline else ["file", "json_pointer"]):
            counts = Counter()
            times, sizes = [], []
            for before, after in zip(corpus, corpus[1:]):
                old, new = fields(before), fields(after)
                expected = {key for key, value in old.items() if new.get(key) == value}
                with TemporaryDirectory() as scratch:
                    usable, elapsed, size = read_actions(Path(scratch), kind, before, after, list(old))
                counts.update(facts=len(old), removed=len(old.keys() - new.keys()), same=len(expected),
                              recheck=len(old) - len(usable), false_use=len(usable - expected),
                              extra=len(expected - usable))
                times.append(elapsed)
                sizes.append(size)
            print(kind, dict(counts), "median_ms", round(median(times), 2), "median_bytes", median(sizes))
            if counts["false_use"] or (kind == "json_pointer" and counts["extra"]):
                raise AssertionError("action mismatch")
            if kind == "file":
                baseline = counts["recheck"]
            elif not baseline or counts["recheck"] * 2 > baseline:
                raise AssertionError("less than 50% reduction in rechecks")


if __name__ == "__main__":
    main()
