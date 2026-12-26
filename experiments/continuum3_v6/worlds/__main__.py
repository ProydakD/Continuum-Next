"""Экспорт открытых Worlds/1: реестр семей и проверка входов, без решения задач."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from . import generate
from .checks import check_project, check_v, pairs, remap, require
from .history import SIZES

COUNTS = {
    "I": {"dev": 4, "check": 4},
    "III": {"dev": 4, "check": 4},
    "VI": {"dev": 8, "check": 8, "admit": 8},
    "V": {"dev": 1, "check": 3},
}
EXTRA = {"III": {"check": 4}}


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":")).encode()


def digest(value):
    return sha256(encode(value)).hexdigest()


def structure(series, rows):
    """Проверка клонов, не полная канонизация изоморфизма произвольных графов."""
    signatures = []
    labels = {}

    def ordinal(key):
        return labels.setdefault(key, len(labels))

    for row in sorted(rows, key=lambda x: x["cell"]):
        if row["panel"] != "main":
            continue
        visible = row["visible"]
        if series == "V":
            events = [dict(e, text=ordinal(e["text"])) for e in visible["events"][:256]]
            query = visible["query"]
            visible = dict(events=events, query=dict(query, text=ordinal(query["text"])))
        elif series == "VI":
            visible = dict(visible, signal=None)
        else:
            labels.clear()
        signatures.append(digest(remap(visible, ordinal)))
    return digest(sorted(signatures))


def stream_hashes(rows):
    # В каждом защитном снимке изменена одна строка. Кодируем общую часть только один раз.
    results = {}
    base = next(row["visible"]["events"] for row in rows if row["panel"] == "main")
    lines = [encode(event) for event in base]
    for main, guard in pairs(rows):
        pivot = check_v(main, guard)
        for row in (main, guard):
            query = encode(row["visible"]["query"])
            if row["panel"] == "guard":
                lines[pivot] = encode(row["visible"]["events"][pivot])
            h = sha256(b'{"events":[')
            h.update(b",".join(lines))
            h.update(b'],"query":' + query + b"}")
            prefixes = {str(n): sha256(b"\n".join(lines[:n]) + b"\n").hexdigest() for n in SIZES}
            results[row["case"]] = dict(visible_sha256=h.hexdigest(), events_sha256=prefixes)
            lines[pivot] = encode(base[pivot])
    return results


def register(series, split, index, assignments, public):
    rows = generate(series, split, index)
    check_project(series, rows)
    project = rows[0]["project"]
    ref = dict(series=series, split=split, index=index, project=project)
    streams = stream_hashes(rows) if series == "V" else {}
    fingerprints = set()
    for row in rows:
        visible = row["visible"]
        hashes = streams[row["case"]] if streams else dict(visible_sha256=digest(visible))
        sha = hashes["visible_sha256"]
        if sha not in fingerprints:
            source = dict(query=visible["query"], events_sha256=hashes["events_sha256"]) if streams else visible
            public.write(encode(dict(visible_sha256=sha, source=source)) + b"\n")
        fingerprints.add(sha)
        labels = {key: row[key] for key in ("case", "pair", "panel", "cell")}
        item = dict(**ref, **labels, **hashes, hidden_sha256=digest(row["hidden"]))
        assignments.write(encode(item) + b"\n")
    return dict(**ref, group=project, content_sha256=digest(sorted(fingerprints)),
                structure_sha256=structure(series, rows), cases=len(rows)), fingerprints


def export(out, extend=None):
    out.mkdir(parents=True, exist_ok=False)
    projects, visible, shapes = set(), set(), set()
    counts = COUNTS if extend is None else EXTRA
    if extend is not None:
        # Дополнительный открытый срез проверяем и против ранее зарегистрированных семейств.
        prior = json.loads((extend / "summary.json").read_bytes())
        require(prior["distribution"] == COUNTS, "unexpected base distribution")
        for name in ("families.jsonl", "assignments.jsonl"):
            raw = (extend / name).read_bytes()
            require(sha256(raw).hexdigest() == prior["files"][name], "changed base registry")
            for line in raw.splitlines():
                item = json.loads(line)
                if name == "families.jsonl":
                    projects.add(item["project"])
                    shapes.add(item["structure_sha256"])
                else:
                    visible.add(item["visible_sha256"])
    old_projects, old_visible = len(projects), len(visible)
    cases, repeats = 0, 0
    with ((out / "families.jsonl").open("xb") as families,
          (out / "assignments.jsonl").open("xb") as assignments,
          (out / "public.jsonl").open("xb") as public):
        for series, sizes in counts.items():
            for split, count in sizes.items():
                start = 0 if extend is None else COUNTS[series][split]
                for index in range(start, start + count):
                    family, stimuli = register(series, split, index, assignments, public)
                    project = family["project"]
                    require(project not in projects and visible.isdisjoint(stimuli), "family overlap")
                    repeats += int(family["structure_sha256"] in shapes)
                    shapes.add(family["structure_sha256"])
                    visible.update(stimuli)
                    projects.add(project)
                    cases += family["cases"]
                    families.write(encode(family) + b"\n")
    files = {f.name: sha256(f.read_bytes()).hexdigest() for f in sorted(out.glob("*.jsonl"))}
    return dict(schema="Worlds/1", distribution=counts, projects=len(projects) - old_projects,
                assignments=cases, unique_visible=len(visible) - old_visible,
                structure_repeats=repeats, files=files,
                mirror_pairs=cases // 2, matching_two_step_pairs=6 * sum(counts["III"].values()),
                closed_families_opened=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--extend", type=Path, help="Существующий основной реестр для сверки")
    args = parser.parse_args()
    target = args.out
    summary = export(target, args.extend)
    (target / "summary.json").write_bytes(encode(summary) + b"\n")
    print(encode(summary).decode())
