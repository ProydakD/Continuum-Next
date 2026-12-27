"""Пересечения в доступной части корпуса. Не делает вывода о данных обучения модели."""
from __future__ import annotations

import argparse
import itertools
import json
import re
import subprocess
import unicodedata
from collections import Counter
from pathlib import Path

from .snapshots import CACHE, SOURCES, digest, manifests

BASE = "c853099725d0c320210fe4efa4dac33869977eb6"
WIDTH = 40
CODE = {".py", ".js", ".cjs", ".mjs"}
META = {"registration.json", "families.json", "sources.json", "scenarios.json",
        "projects.json", "corpus.json", "inputs.json", "manifest.json"}


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold()


def fingerprints(text):
    tokens = re.findall(r"\w+|[^\w\s]", normalize(text))
    windows = set()
    for i in range(len(tokens) - WIDTH + 1):
        block = "\x1f".join(tokens[i:i+WIDTH])
        windows.add(digest(block.encode()))
    return digest("\x1f".join(tokens).encode()), windows


def features(meta):
    family = meta["family"]
    rows = meta["events"]
    normalized, windows, seen = set(), set(), set()
    paths = SOURCES[family][2:]
    for sha, hashes in meta["files"].items():
        for path in paths:
            raw = (CACHE / "snapshots" / family / sha / path).read_bytes()
            if digest(raw) != hashes[path]:
                raise ValueError(f"{family}: {sha} {path}")
            if hashes[path] in seen:
                continue
            seen.add(hashes[path])
            fingerprint, blocks = fingerprints(raw.decode())
            normalized.add(fingerprint)
            windows.update(blocks)
    return {
        "root_commits": set(meta["roots"]), "urls": {meta["url"]},
        "code_paths": set(paths), "code_files": normalized, "windows": windows,
        "revisions": set(meta["files"]),
        "summary": {normalize(r["summary"]) for r in rows},
        "scenario": {normalize(canonical([r["kind"], r["summary"], r["inputs"]])) for r in rows},
        "input": {normalize(canonical(i)) for r in rows for i in r["inputs"]},
        "primary_argument": {normalize(canonical(r["inputs"][0]["args"][0])) for r in rows},
        "call": {i["call"] for r in rows for i in r["inputs"]},
        "kinds": {r["kind"] for r in rows},
    }


def pairs(all_features):
    result = []
    for left, right in itertools.combinations(sorted(all_features), 2):
        a, b = all_features[left], all_features[right]
        matches = {k: len(a[k] & b[k]) for k in a}
        result.append({
            "pair": [left, right], "intersections": matches,
            "shared_vocabulary": sorted(a["kinds"] & b["kinds"]),
            "window_fraction_of_smaller": matches["windows"] / min(len(a["windows"]), len(b["windows"])),
        })
    return result


def historical_files(repo):
    """Только код открытых опытов, документация и описания корпусов, без архивов и сырых ответов."""
    cmd = ["git", "-C", repo, "--no-replace-objects"]
    tree = subprocess.check_output([*cmd, "ls-tree", "-r", BASE, "--", "experiments", "artifacts"])
    objects = {}
    for entry in tree.decode().splitlines():
        details, path = entry.split("\t", 1)
        p = Path(path)
        if re.search(r"(?i)private|secret|credential|/raw/|/logs?/|\.env", path):
            continue
        if p.suffix not in CODE | {".md"} and p.name not in META:
            continue
        mode, kind, oid = details.split()
        if kind == "blob" and mode in ("100644", "100755"):
            objects[path] = oid
    batch = subprocess.check_output(
        [*cmd, "cat-file", "--batch"], input="".join(v + "\n" for v in objects.values()).encode()
    )
    start = 0
    for path, oid in objects.items():
        end = batch.index(b"\n", start)
        actual, kind, length = batch[start:end].decode().split()
        if actual != oid or kind != "blob":
            raise ValueError(path)
        start = end + 1
        raw = batch[start:start+int(length)]
        start += int(length) + 1
        yield path, raw.decode("utf-8", errors="replace")


def history(repo, all_features):
    totals, found = Counter(), Counter()
    union = {k: set.union(*(a[k] for a in all_features.values())) for k in next(iter(all_features.values()))}
    pattern = re.compile(r"(?<!\w)(?:humanize|pluralize|slugify|(?:python-)?markdown2|tinycolor2?)(?!\w)")
    short = {s for s in union["primary_argument"] if len(s) >= 12}
    for path, text in historical_files(repo):
        suffix = Path(path).suffix
        totals[suffix] += 1
        normalized = normalize(text)
        if pattern.search(normalized) or pattern.search(normalize(path)):
            found["project_name"] += 1
        if any(path.endswith("/" + p) for p in union["code_paths"]):
            found["code_path_suffix"] += 1
        if any(s in normalized for s in union["summary"]):
            found["summary"] += 1
        if any(s in normalized for s in short):
            found["long_primary_argument"] += 1
        if any(sha in normalized for sha in union["revisions"]):
            found["revision"] += 1
        if suffix in CODE:
            fingerprint, windows = fingerprints(text)
            if fingerprint in union["code_files"]:
                found["code_file"] += 1
            if windows & union["windows"]:
                found["window"] += 1
    return {"base": BASE, "scanned_files": dict(totals), "files_with_match_nonzero": dict(found),
            "long_primary_arguments_scanned": len(short)}


def analyze(repo=None):
    data = {m["family"]: features(m) for split in ("dev", "heldout") for m in manifests(split)}
    report = {
        "width": WIDTH, "counts": {f: {k: len(v) for k, v in d.items()} for f, d in data.items()},
        "pairs": pairs(data),
    }
    if repo is not None:
        report["history"] = history(repo, data)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, help="Корень Git Continuum-Next, опционально")
    print(json.dumps(analyze(parser.parse_args().history), indent=2, ensure_ascii=False, sort_keys=True))
