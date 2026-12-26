"""Worlds/1. Публичный конструктор открытых семейств; содержимое hidden передаётся только судье."""

from hashlib import sha256
from importlib import import_module
from random import Random

SERIES = ("I", "III", "V", "VI")
OPEN_SPLITS = ("dev", "check", "admit")


def token(rng):
    return f"{rng.getrandbits(64):016x}"


class Family:
    """Разные потоки для назначения ID, входов, прибора и порядка выдачи."""

    def __init__(self, series, split, index, nonce=b""):
        if series not in SERIES or type(index) is not int or index < 0:
            raise ValueError("invalid series or family index")
        self.index = index
        self.closed = split == "final"
        key = sha256(f"Worlds/1:{series}:{split}:{index}:".encode() + nonce).digest()
        self.rng = Random(key + b"scenario")
        self.instrument = Random(key + b"instrument")
        self.ids = Random(key + b"identity")
        self.order = Random(key + b"order")
        self.project = token(self.ids)
        self.rows = []

    def add(self, panel, cell, pair, visible, hidden):
        self.rows.append(dict(project=self.project, case=token(self.ids), panel=panel,
                              cell=cell, pair=pair, visible=visible, hidden=hidden))


def _build(series, split, index, nonce=b""):
    family = Family(series, split, index, nonce)
    modules = {"I": "provenance", "III": "migrations", "V": "history", "VI": "decisions"}
    import_module("." + modules[series], __name__).populate(family)
    family.order.shuffle(family.rows)
    return family.rows


def generate(series, split, index):
    """Только открытые исходные условия; один родительский проект на вызов."""
    if split not in OPEN_SPLITS:
        raise ValueError("not an open split")
    return _build(series, split, index)


def closed_families(series, count, *, nonce):
    """Для координатора после допуска. Воспроизводимый ввод от координатора, не от решателя."""
    if not isinstance(nonce, bytes) or len(nonce) < 32 or type(count) is not int or count < 1:
        raise ValueError("separate closed seed and positive count required")
    return (_build(series, "final", index, nonce) for index in range(count))
