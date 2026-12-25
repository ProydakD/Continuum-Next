"""Transfer5: создание синтетических назначений, без судьи и политик."""

from collections.abc import Iterator

from ._applicability import PRICE_PAIRS, applicability
from ._evidence import evidence
from ._models import models
from ._project import Project
from ._routing import routing

__all__ = ["PRICE_PAIRS", "generate"]

_BUILDERS = {"I": applicability, "II": evidence, "III": models, "IV": routing}


def generate(study: str, split: str, seed: int, n: int) -> Iterator[dict]:
    """Выдать n целых проектов (III — блоков). Порядок внутри единицы случаен."""
    if study not in _BUILDERS or split not in ("dev", "check", "final"):
        raise ValueError("invalid study or split")
    if type(seed) is not int or type(n) is not int or n < 1:
        raise ValueError("expected an integer seed and a positive integer n")
    for index in range(n):
        project = Project(study, split, seed, index)
        rows = list(_BUILDERS[study](project))
        project.order.shuffle(rows)
        yield from rows
