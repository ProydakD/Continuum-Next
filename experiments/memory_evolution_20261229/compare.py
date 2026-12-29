"""Сравнить проверку всего файла и отдельных значений TOML на истории выпусков."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from urllib.request import urlopen

import tomlkit

from continuum_next.ledger import canonical
from continuum_next.memory import ProjectStore
from continuum_next.projects import resolve_project


CORPUS = {
    "pydantic/pydantic": ("pyproject.toml", [f"v2.{i}.0" for i in range(4, 13)]),
    "psf/black": ("pyproject.toml", [
        "23.1.0", "23.3.0", "23.7.0", "23.9.0", "23.10.0", "23.11.0", "23.12.0",
        "24.1.0", "24.2.0", "24.3.0", "24.4.0", "24.8.0", "24.10.0", "25.1.0",
    ]),
    "BurntSushi/ripgrep": ("Cargo.toml", ["12.0.0", "12.1.0", "13.0.0", "14.0.0", "14.1.0"]),
}
CORPUS_SHA256 = {
    "pydantic/pydantic": "af050f09e7ad1b8e392dd688fec173cf7f5838e958a55d07b466646541dec72d",
    "psf/black": "2a0930e29eb6fdd1c5ffe7b87b2fba76d04e1c4e13a42a3ffc81949da1ff509d",
    "BurntSushi/ripgrep": "ffef6f3abae868d7cc9dc919f10bfa948be13b860e15257a74ab63ecde4ecdc9",
}
SECTIONS = {
    "pyproject.toml": [
        "build-system", "project.version", "project.requires-python", "project.dependencies",
        "project.optional-dependencies", "project.scripts", "tool.black", "tool.ruff", "tool.mypy", "tool.pytest",
    ],
    "Cargo.toml": [
        "package.version", "package.edition", "package.rust-version", "dependencies", "dev-dependencies",
        "build-dependencies", "workspace.dependencies", "features",
    ],
}


def releases(repo, fetch):
    filename, tags = CORPUS[repo]
    directory = Path(".work/memory-evolution-20261229") / repo.split("/")[1]

    def read(tag):
        path = directory / f"{tag}.toml"
        if fetch and not path.exists():
            url = f"https://raw.githubusercontent.com/{repo}/{tag}/{filename}"
            with urlopen(url, timeout=20) as response:
                body = response.read()
            tomlkit.parse(body.decode("utf-8"))
            path.write_bytes(body)
        return path.read_bytes()

    if fetch:
        directory.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(4) as pool:
        return list(pool.map(read, tags))


def fields(filename, raw):
    document = tomlkit.parse(raw.decode("utf-8")).unwrap()

    def leaves(key, value):
        if isinstance(value, dict):
            for name, child in value.items():
                yield from leaves((*key, name), child)
        elif type(value) in (str, bool, int) or (isinstance(value, list) and all(type(s) is str for s in value)):
            yield key, (type(value), value)

    result = {}
    for section in SECTIONS[filename]:
        key = tuple(section.split("."))
        node = document
        for part in key:
            if not isinstance(node, dict) or part not in node:
                break
            node = node[part]
        else:
            result.update(leaves(key, node))
    return result


def compare_pair(root, filename, before, after, keys, kind):
    path = root / filename
    path.write_bytes(before)
    home = root / "profile"
    project = resolve_project(root, home)
    base = dict(kind=kind, path=filename, conditions="local", source="manifest")
    sources = [base]
    if kind == "toml_key":
        sources = [dict(base, source=f"field{i}", key=list(key)) for i, key in enumerate(keys)]
    raw = canonical(dict(workspace=project.workspace, sources=sources)).encode()
    binding = home / "bindings" / (project.identity + ".json")
    binding.parent.mkdir(parents=True)
    binding.with_suffix(".watch.json").write_bytes(raw)
    binding.write_bytes(canonical(dict(schema=1, watch_sha256=sha256(raw).hexdigest())).encode())
    store = ProjectStore(resolve_project(root, home), actor="reader", strict=True)
    signals = store.scan(project.workspace)["signals"]
    notes = {}
    for i, key in enumerate(keys):
        signal = signals[0 if kind == "file" else i]
        title = f"configvalue{i:03}"
        saved = store.remember(title, text=f"Declared value of {key}", observation="Read from manifest",
                               source=signal["source"], conditions="local", project_version="before",
                               sha256_hex=signal["observed"]["sha256"], complete_basis=True)
        notes[title] = (saved["task_id"], key)
    path.write_bytes(after)
    usable = set()
    start = perf_counter()
    for title, (task_id, key) in notes.items():
        result = store.recall(title, conditions="local", version="after", require_match=True, limit=1)
        card, = result["current"]["matches"]
        row, = card["claims"]
        if card["task_id"] != task_id or card["truncated"] or row["id"] != "note":
            raise AssertionError("unexpected note")
        if row["action"] == "use":
            usable.add(key)
        elif row["action"] != "recheck" or "text" in row:
            raise AssertionError("unexpected action or visible stale text")
    return usable, (perf_counter() - start) * 1000 / len(notes), len(raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="скачать недостающие манифесты с GitHub")
    parser.add_argument("--baseline", action="store_true", help="запустить только контроль file")
    args = parser.parse_args()
    for repo, (filename, tags) in CORPUS.items():
        series = releases(repo, args.fetch)
        digest = sha256(b"".join(sha256(raw).digest() for raw in series)).hexdigest()
        if digest != CORPUS_SHA256[repo]:
            raise ValueError(f"{repo}: corpus changed, got {digest}")
        values = [fields(filename, raw) for raw in series]
        print(repo, len(tags), digest, flush=True)
        for kind in (["file"] if args.baseline else ["file", "toml_key"]):
            counts = Counter()
            timings, sizes = [], []
            for i, (before, after) in enumerate(pairwise(series)):
                old, new = values[i:i + 2]
                same = {key for key, value in old.items() if new.get(key) == value}
                with TemporaryDirectory() as work:
                    usable, ms, size = compare_pair(Path(work).resolve(), filename, before, after, old, kind)
                expected = set(old) if before == after else set()
                if kind == "toml_key":
                    expected = same
                if usable != expected:
                    raise AssertionError((repo, tags[i], kind, usable ^ expected))
                counts.update(facts=len(old), same=len(same), missing_or_unsupported=len(old.keys() - new.keys()),
                              transitions_with_recheck=int(len(usable) < len(old)),
                              recheck=len(old) - len(usable), false_use=len(usable - same))
                timings.append(ms)
                sizes.append(size)
            print(kind, dict(counts), "median_ms", round(median(timings), 2), "median_bytes", median(sizes),
                  flush=True)
            if kind == "file":
                baseline = counts["recheck"]
            elif not baseline or counts["recheck"] * 10 > baseline * 7:
                raise AssertionError("less than 30% reduction in rechecks")


if __name__ == "__main__":
    main()
