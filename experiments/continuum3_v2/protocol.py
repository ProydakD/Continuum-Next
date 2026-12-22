"""Общие входы v2. Автор получает public.py и открытые пакеты, не этот модуль."""
from __future__ import annotations

import gzip
from hashlib import sha256
import json
from pathlib import Path
from random import Random

from continuum_next import __version__

from . import public, worlds

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CORE = "7d350a747dd7dad87a009a41e1d070c2c153276633d77c822ad78e8d77b5bff4"
VERSION = "continuum.transfer/2"
LIMITS = dict(probes=1, calibrations=1, author_calls=2, reader_calls=1, max_lines=50000,
              max_allocated_bytes=4_194_304, max_seconds=2, max_reply_bytes=4096,
              wall_per_world_seconds=45, recomputations=[None, 1, 0])


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(encode(value).encode()).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def save(path, value):
    """Файл публикуется только целиком. Конкурентный писатель не затирает журнал."""
    from os import link
    import tempfile

    path = Path(path)
    raw = (encode(value) + "\n").encode()
    if path.suffix == ".gz":
        raw = gzip.compress(raw, compresslevel=6, mtime=0)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as staging:
        staging.write(raw)
    try:
        link(staging.name, path)
    finally:
        Path(staging.name).unlink()


def load(path):
    path = Path(path)
    raw = path.read_bytes()
    if path.suffix == ".gz":
        raw = gzip.decompress(raw)
    value = json.loads(raw)
    require(raw == (encode(value) + "\n").encode(), "non-canonical or incomplete journal")
    return value


def fingerprint(files):
    return {p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(files)}


def versions(*modules):
    require(__version__ == "2.3.1" and digest(fingerprint((ROOT / "continuum_next").glob("*.py"))) == CORE,
            "core drift: use the frozen 2.3.1 sources")
    common = ("protocol", "public", "worlds", "score", "journal", "cycle")
    paths = [HERE / (name + ".py") for name in (*common, *modules)]
    return dict(schema=VERSION, core=__version__, core_sha256=CORE, files=fingerprint(paths), limits=LIMITS)


def schedule(split, salt, count):
    """Сбалансированная смена позиции и независимое чередование чтений."""
    require(count > 0 and count % 2 == 0, "need an even number of worlds")
    rng = Random(encode([VERSION, split, salt]))
    flips = [0, 1] * (count // 2)
    rng.shuffle(flips)
    specs = []
    for i, index in enumerate(flips):
        family = worlds.FAMILIES[i % len(worlds.FAMILIES)]
        seed = digest([split, salt, i])
        spec = dict(seed=seed, family=family, changed_index=index)
        order = ["C", "E", "changed"]
        rng.shuffle(order)
        specs.append(dict(world=spec, commitment=digest(worlds.generate(**spec)),
                          reader_order=order, order=rng.sample("ABCDE", 5)))
    return specs


def generate(spec):
    world = worlds.generate(**spec["world"])
    require(digest(world) == spec["commitment"], "world drift")
    return world


def note(rules):
    return "\n".join(
        "{source} @ {version} in {environment} only: field {field}, exception {exception}, "
        "operation {op}. Measurements: {ids}.".format(**r, **r["formula"], ids=", ".join(r["basis"]))
        for r in rules)


def parse_note(text):
    """Детерминированное обратное представление для программного читателя D."""
    result = []
    for line in text.splitlines():
        scope, rest = line.split(" only: field ")
        source, where = scope.split(" @ ")
        version, env = where.split(" in ")
        field, rest = rest.split(", exception ")
        exception, rest = rest.split(", operation ")
        op, basis = rest.split(". Measurements: ")
        result.append(dict(source=source, version=version, environment=env, basis=basis[:-1].split(", "),
                           formula=dict(field=field, exception=exception, op=op)))
    require(note(result) == text, "memo is not reversible")
    return result


def view(arm, question, history, rules):
    require(arm in tuple("ABCDE"), "unknown arm")
    if arm == "C":
        visible = rules
    elif arm == "E":
        visible = [r for r in rules if public.binding(r) == public.binding(question["inputs"][1])]
    else:
        visible = []
    return dict(question=question, history=history if arm != "A" else [],
                rules=visible, memo=note(rules) if arm == "D" else "")


def verify_pair(c, e, *, complete=True):
    """Проверка фактических байтов после сериализации, а не только объектов до неё."""
    require(set(c) == set(e) == {"question", "history", "rules", "memo"} and c["memo"] == "", "extra channel")
    require(all(set(r) == {"source", "version", "environment", "id", "x", "y"} for r in c["history"]),
            "not raw measurements")
    require(all(set(r) == {"source", "version", "environment", "formula", "basis"} for r in c["rules"]),
            "unknown rule field")
    refs = {r["id"] for r in c["history"]}
    require(len(refs) == len(c["history"]), "repeated measurement")
    inputs = [public.binding(i) for i in c["question"]["inputs"]]
    require(len(inputs) == 2 and inputs[0] != inputs[1], "expected two distinct inputs")
    identities = [public.binding(r) for r in c["rules"]]
    require(identities == [i for i in inputs if i in identities], "extra or unordered rule")
    for rule in c["rules"]:
        rows = [r for r in c["history"] if public.binding(r) == public.binding(rule)]
        require(rule["basis"] == [r["id"] for r in rows] and public.candidates(
            c["question"]["inputs"][inputs.index(public.binding(rule))], rows) == [rule["formula"]],
                "invalid publication")
    require(not complete or identities == inputs, "incomplete reader pair")
    expected = view("E", c["question"], c["history"], c["rules"])
    require(encode(e) == encode(expected) and encode(e["history"]) == encode(c["history"]),
            "C/E inputs differ outside the early rule")
    return digest(c["history"])
