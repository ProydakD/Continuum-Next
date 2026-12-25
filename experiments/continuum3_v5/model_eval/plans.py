"""Порядок, сверка открытой сетки и долговечное сохранение очереди III."""

import json
from collections import Counter, defaultdict
from hashlib import file_digest, sha256
from itertools import product
from pathlib import Path

from .forms import CHOICE, MODELS, TEXTS, as_text, body, compact, derive


ORDER_SEED = "T5.III.order.2026-12-25.v1"
SELECTION = "max B pair accuracy (grid/extra equal), min total_tokens if complete for both, then TXT id"


def digest(value):
    return sha256(compact(value).encode()).hexdigest()


def file_hash(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def read_lines(path):
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            yield json.loads(line)


def save(path, items):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        for item in items:
            stream.write(compact(item) + "\n")


def validate_blocks(rows):
    """Сверка полноты вне политик. Истину и различимость отдельно проверяет oracle."""
    blocks = defaultdict(list)
    if not rows or len(set(r["project"] for r in rows)) != len(rows):
        raise ValueError("empty input or repeated project")
    for row in rows:
        blocks[row["private"]["block"]].append(row["private"])
    expected = Counter(product(range(5), range(13), range(2)))
    sizes = Counter(exact=12, grid=130, extra=12, recover=6, refuse=6)
    for block, cases in blocks.items():
        cells = Counter((c["component"], c["position"], c["order"]) for c in cases
                        if c["variant"] == "grid")
        if cells != expected or Counter(c["variant"] for c in cases) != sizes:
            raise ValueError(f"unbalanced III block: {block}")
    return len(blocks)


def ordered(rows):
    """Не менять назначенный порядок двух зеркал; ветви перемешиваются отдельно."""
    for row in sorted(rows, key=lambda x: digest([ORDER_SEED, x["project"]])):
        first, second = row["visible"]["mirrors"]
        for world, view in (("m0", first), ("m1", second)):
            yield dict(project=row["project"], case=row["case"], world=world), view


def assignments(identity, view, presentations):
    for role, name in sorted(presentations, key=lambda key: digest([ORDER_SEED, identity, key])):
        yield dict(study="III", project=identity["project"], world=identity["world"],
                   branch=name, role=role, repeat=0, step=0, phase="choice",
                   body=body(view, role, presentations[role, name]))


def write_plan(source, out, phase, rows, rules, queue, extra_files=(), **evidence):
    blocks = validate_blocks(rows)
    files = ("__init__.py", "__main__.py", "forms.py", "plans.py", *extra_files)
    hashes = {name: file_hash(Path(__file__).with_name(name)) for name in files}
    plan = dict(series=f"III-{phase}-v1", stage="check" if phase == "tune" else phase,
                builder=digest(hashes), contracts={"choice": CHOICE}, assignments=queue)
    save(out / "rules.jsonl", rules)
    save(out / "plan.json", [plan])
    manifest = dict(phase=phase, source_sha256=file_hash(source), scripts=hashes,
                    builder=plan["builder"], order_seed=ORDER_SEED, selection=SELECTION,
                    formats=TEXTS, blocks=blocks, projects=len(rows), assignments=len(queue),
                    rules_sha256=file_hash(out / "rules.jsonl"), plan_sha256=file_hash(out / "plan.json"),
                    **evidence)
    save(out / "manifest.json", [manifest])
    return manifest


def tune(source, out):
    rows = list(read_lines(source))
    out.mkdir(parents=True, exist_ok=False)
    queue, rules = [], []
    for identity, view in ordered(rows):
        variants = {(role, style): as_text(view["history"], style)
                    for role in MODELS for style in TEXTS}
        queue.extend(assignments(identity, view, variants))
        rules.append(dict(**identity, rule=derive(view)))
    return write_plan(source, out, "tune", rows, rules, queue)
