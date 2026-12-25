"""Пакетная очередь: один вход, непересекающиеся блоки, один глобальный отчёт."""

import argparse
from collections import Counter, OrderedDict
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path

from .ledger import digest, read, require, write


def partition(source, out, expected, size):
    """Потоковый вход. Даже перемешанные строки проекта идут в один блок."""
    require(expected >= 1 and size >= 1, "invalid sample size")
    root = out / "input"
    root.mkdir(parents=True)
    by_project, origins = {}, {}
    streams = OrderedDict()
    counts = Counter()
    sha = hashlib.sha256()
    try:
        with source.open("rb") as stream:
            for line in stream:
                sha.update(line)
                row = json.loads(line)
                project, origin = row["project"], row["private"]["origin"]
                block = by_project.setdefault(project, f"b{len(by_project) // size:06d}")
                require(origins.setdefault(project, origin) == origin, "changed project origin")
                if block not in streams:
                    if len(streams) == 12:
                        streams.popitem(last=False)[1].close()
                    streams[block] = (root / f"{block}.jsonl").open("ab")
                streams.move_to_end(block)
                streams[block].write(line if line.endswith(b"\n") else line + b"\n")
                counts[project] += 1
    finally:
        for stream in streams.values():
            stream.close()
    require(len(by_project) == len(set(origins.values())) == expected, "non-independent roster")
    require(set(counts.values()) == {42}, "incomplete or duplicated project")
    roster = sorted(by_project)
    write(out / "roster.json", roster)
    return dict(projects=expected, cases=sum(counts.values()), roster_sha256=digest(roster),
                input_sha256=sha.hexdigest(), blocks=sorted(set(by_project.values())))


def _work(item):
    args, block = item
    root = args.out
    path = root / "input" / f"{block}.jsonl"
    local = root / "local" / block
    exposed = root / "public" / block
    public = exposed / "public"
    if args.phase == "assign":
        from .controller import assign
        return assign(path, local, args.split, args.freeze, public)
    if args.phase == "plan":
        from .runner import plan
        return plan(exposed, args.scratch or public, 1)
    if args.phase == "observe":
        from .controller import observe
        return observe(path, local, public)
    if args.phase == "answer":
        from .runner import answer
        return answer(exposed)
    if args.phase == "score":
        from .analysis import score
        return score(path, local, args.dest / "partials" / block, public, partial=True)
    raise ValueError(args.phase)


def _dispatch(args, blocks):
    require(args.workers > 0, "positive workers required")
    with ProcessPoolExecutor(args.workers) as pool:
        return dict(zip(blocks, pool.map(_work, ((args, b) for b in blocks)), strict=True))


def _seal(root, stage):
    entries = read(root / "public" / f"{stage}.json")
    require(entries, "empty queue")
    for block, stamp in entries.items():
        path = root / "public" / block / "public" / f"{stage}.lock"
        require(read(path) == stamp, "stale " + stage + " in " + block)
    return entries


def _check_roster(root, manifest):
    roster = read(root / "roster.json")
    require(len(roster) == len(set(roster)) == manifest["projects"]
            and digest(roster) == manifest["roster_sha256"], "roster mismatch")
    parts = manifest["parts"]
    require(set(manifest["blocks"]) == set(parts), "changed blocks")
    require(_seal(root, "assignments") == {b: part["assignments"] for b, part in parts.items()},
            "assignment seal")
    for block, part in parts.items():
        require(read(root / "local" / block / "manifest.json") == part, "changed block manifest")
        for key in ("split", "baseline", "freeze_sha256"):
            require(part[key] == manifest[key], key)
    return roster


def merge(root, partial_root, dest):
    """Сверить каждый блок и его сырой журнал до подсчёта по полному roster."""
    from .analysis import Totals, finalize
    from .policy import ARMS

    manifest = read(root / "manifest.json")
    roster = _check_roster(root, manifest)
    stamps = read(partial_root / "partials.json")
    runs = _seal(root, "runs")
    require(stamps.keys() == manifest["parts"].keys() == runs.keys(), "missing or extra block")
    aggregates = Totals()
    seen = set()
    mismatches = n = 0
    with (dest / "events.jsonl").open("xb") as target:
        for block, part in manifest["parts"].items():
            folder = partial_root / "partials" / block
            raw = read(folder / "partial.json")
            require(digest(raw) == stamps[block] and raw["manifest_sha256"] == digest(part),
                    "wrong partial: " + block)
            require(raw["assignments"] == part["assignments"] and raw["runs"] == runs[block],
                    "wrong stream: " + block)
            projects = set(raw["roster"])
            require(not (seen & projects) and len(projects) == part["projects"]
                    and digest(raw["roster"]) == part["roster_sha256"], "overlap: " + block)
            seen.update(projects)
            require(raw["n"] == len(projects) * 42, "wrong case count")
            n += raw["n"]
            mismatches += raw["mismatches"]
            for key, counts in raw["groups"]:
                aggregates.groups[tuple(key)].update(counts)
            for key, counts in raw["projects"]:
                require(key[1] in projects and tuple(key) not in aggregates.projects, "cross-project")
                aggregates.projects[tuple(key)] = {k: Counter(v) for k, v in counts.items()}
            for tag, ((size, _), event) in raw["examples"].items():
                aggregates.example(tag, event, size)
            aggregates.profile.update(raw["profile"])
            aggregates.calls.update(raw["calls"])
            sha = hashlib.sha256()
            lines = 0
            with (folder / "events.jsonl").open("rb") as stream:
                while data := stream.read(1024 * 1024):
                    target.write(data)
                    sha.update(data)
                    lines += data.count(b"\n")
            require(sha.hexdigest() == raw["events_sha256"] and lines == len(ARMS) * raw["n"],
                    "changed event stream: " + block)
    require(seen == set(roster) and n == manifest["cases"], "incomplete merge")
    for arm in ARMS:
        require(aggregates.groups["all", arm]["n"] == n, "missing arm: " + arm)
    return finalize(dest, manifest, roster, aggregates, mismatches, n,
                    digest(_seal(root, "assignments")), digest(runs))


def _parse(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="phase", required=True)
    for name in ("assign", "plan", "observe", "answer", "score", "merge"):
        sub = subs.add_parser(name)
        if name == "assign":
            sub.add_argument("input", type=Path)
            sub.add_argument("--split", choices=("dev", "check", "final"), required=True)
            sub.add_argument("--freeze", type=Path)
            sub.add_argument("--expected", type=int, required=True)
            sub.add_argument("--size", type=int, default=32)
        sub.add_argument("out", type=Path)
        if name != "merge":
            sub.add_argument("--workers", type=int, default=1)
        if name == "plan":
            sub.add_argument("--scratch", type=Path)
        if name == "score":
            sub.add_argument("--recount", type=Path)
        if name == "merge":
            sub.add_argument("dest", type=Path)
    return parser.parse_args(argv)


def batch(argv):
    args = _parse(argv)
    root, phase = args.out, args.phase
    if phase == "assign":
        manifest = partition(args.input, root, args.expected, args.size)
        parts = _dispatch(args, manifest["blocks"])
        first = next(iter(parts.values()))
        manifest.update(parts=parts, split=args.split, baseline=first["baseline"],
                        freeze_sha256=first["freeze_sha256"], study="II")
        write(root / "public/assignments.json", {b: part["assignments"] for b, part in parts.items()})
        _check_roster(root, manifest)
        write(root / "manifest.json", manifest)
        return dict(phase=phase, blocks=len(parts), projects=args.expected,
                    cases=manifest["cases"], manifest_sha256=digest(manifest))
    if phase == "merge":
        args.dest.mkdir(parents=True)
        return merge(root, root, args.dest)
    stages = ("assignments", "plans", "readings", "runs")
    i = ("plan", "observe", "answer", "score").index(phase)
    previous = _seal(root, stages[i])
    require(previous.keys() == _seal(root, "assignments").keys(), "missing block")
    if phase in ("observe", "score"):
        _check_roster(root, read(root / "manifest.json"))
    if phase == "score":
        args.dest = args.recount or root
        if args.recount:
            args.dest.mkdir(parents=True)
        stamps = _dispatch(args, list(previous))
        write(args.dest / "partials.json", stamps)
        return merge(root, args.dest, args.dest)
    stamps = _dispatch(args, list(previous))
    write(root / "public" / (stages[i+1] + ".json"), stamps)
    return dict(phase=phase, blocks=len(stamps), sha256=digest(stamps))
