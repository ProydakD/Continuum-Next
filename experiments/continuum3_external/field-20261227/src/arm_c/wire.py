"""Точный JSON и транспорт. 161/170 адаптированы из experiments/tide (c8530997)."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import sys

NATIVE = "continuum.context/1"


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def parse(text):
    def unique(pairs):
        row = dict(pairs)
        if len(pairs) != len(row):
            raise ValueError("Повтор поля JSON")
        return row

    def invalid(value):
        raise ValueError(f"Недопустимый литерал JSON: {value}")

    return json.loads(text, object_pairs_hook=unique, parse_constant=invalid)


def digest(value):
    return sha256(canonical(value).encode()).hexdigest()


def size(value):
    return len(canonical(value).encode())


@lru_cache(maxsize=1)
def product():
    """Только новый прогон с эталонной версией. Чтение сводок вне репозитория автономно."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "continuum_next" / "compact.py").is_file():
            sys.path.insert(0, str(parent))
            break
    import continuum_next
    from continuum_next.compact import compact_context, expand_context
    from continuum_next.context import _fit_context

    if continuum_next.__version__ != "2.7.4":
        raise RuntimeError("Для нового прогона требуется Continuum Next 2.7.4")
    return compact_context, expand_context, _fit_context


def _groups(obj):
    cards = obj["matches"]
    claims = [claim for card in cards for claim in card["claims"]]
    return cards, claims, [ob for claim in claims for ob in claim["evidence"]]


def template(obj):
    body = deepcopy(obj)
    templates = []
    for group in _groups(body):
        defaults = {}
        common = set.intersection(*(set(row) for row in group)) if group else set()
        for key in sorted(common - {"claims", "evidence"}):
            mode, count = Counter(canonical(row[key]) for row in group).most_common(1)[0]
            if count > 1:
                defaults[key] = parse(mode)
                for row in group:
                    if canonical(row[key]) == mode:
                        del row[key]
        templates.append(defaults)
    return [templates, body]


def _expand_template(packet):
    templates, body = packet
    for defaults, group in zip(templates, _groups(body), strict=True):
        for row in group:
            for k, v in defaults.items():
                row.setdefault(k, deepcopy(v))
    return body


def fold(values):
    if not values:
        return ["*", []]
    keys = [canonical(x) for x in values]
    mode, count = Counter(keys).most_common(1)[0]
    if count == len(values):
        return ["=", values[0]]
    choices = [["*", values], ["!", parse(mode), {str(i): v for i, v in enumerate(values) if keys[i] != mode}]]
    if all(isinstance(v, dict) for v in values):
        common = set.intersection(*(set(v) for v in values))
        if common:
            fields = {k: fold([v[k] for v in values]) for k in sorted(common)}
            extras = [{k: v[k] for k in sorted(v.keys() - common)} for v in values]
            choices.append(["d", fields, fold(extras)] if any(extras) else ["d", fields])
    if all(isinstance(v, list) for v in values) and len({len(v) for v in values}) == 1:
        choices.append(["l", [fold(list(col)) for col in zip(*values, strict=True)]])
    return min(choices, key=size)


def unfold(tree, i):
    tag, body, *rest = tree
    if tag == "=":
        return deepcopy(body)
    if tag == "*":
        return deepcopy(body[i])
    if tag == "!":
        return deepcopy(rest[0].get(str(i), body))
    if tag == "l":
        return [unfold(child, i) for child in body]
    if tag == "d":
        extra = unfold(rest[0], i) if rest else {}
        return {**extra, **{k: unfold(v, i) for k, v in body.items()}}
    raise ValueError(f"Неизвестный тег {tag}")


def encode(obj, codec):
    if codec == "native":
        return obj
    if codec == "compact":
        return product()[0](obj)
    if codec == "161":
        return template(obj)
    if codec == "170":
        header = dict(obj)
        cards = header.pop("matches")
        return [header, len(cards), fold(cards)]
    if codec == "170-rows":
        # Один запрос может содержать всего одну задачу: тот же fold, но по её строкам.
        packed = []
        for card in obj["matches"]:
            body = dict(card)
            claims = body.pop("claims")
            packed.append([body, len(claims), fold(claims)])
        return {**obj, "matches": packed}
    raise ValueError(codec)


def decode(packet, codec):
    if codec == "native":
        return packet
    if codec == "compact":
        return product()[1](packet)
    if codec == "161":
        return _expand_template(packet)
    if codec == "170":
        header, count, tree = packet
        return {**header, "matches": [unfold(tree, i) for i in range(count)]}
    if codec == "170-rows":
        cards = [{**head, "claims": [unfold(tree, i) for i in range(n)]} for head, n, tree in packet["matches"]]
        return {**packet, "matches": cards}
    raise ValueError(codec)


def roundtrip(obj, codec):
    packet = encode(obj, codec)
    restored = decode(parse(canonical(packet)), codec)
    return packet, restored, canonical(restored) == canonical(obj)
