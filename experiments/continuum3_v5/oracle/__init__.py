"""Независимые сертификаты Transfer5. Никогда не передавать их участнику."""

from collections.abc import Iterable

from . import applicability, composition, evidence, routing
from .composition import verify_rules
from .validation import digest, fields, identifier, require

__all__ = ["certify", "certify_many", "verify_rules"]

_STUDIES = {"I": applicability, "II": evidence, "III": composition, "IV": routing}


def certify(study: str, row: dict) -> dict:
    """Проверить строку и вернуть свидетельство. Не проверяет соседние строки."""
    try:
        require(study in _STUDIES, "неизвестное исследование")
        fields(row, "project case visible private")
        identifier(row["project"])
        identifier(row["case"])
        identifier(row["private"]["origin"])
        identifier(row["private"]["family"])
        proof = _STUDIES[study].certify(row["visible"], row["private"])
        return {"schema": "continuum.transfer/5", "study": study, "project": row["project"],
                "case": row["case"], "row_sha256": digest(row), **proof}
    except (KeyError, TypeError, IndexError) as error:
        raise ValueError(f"{study}: ошибочное поле или ссылка") from error


def certify_many(study: str, rows: Iterable[dict]) -> list[dict]:
    """Проверить полные проекты или блоки III. Сохраняет порядок строк."""
    records = list(rows)
    require(records, "пустая выборка")
    proofs, assigned = [], set()
    for index, row in enumerate(records):
        try:
            proof = certify(study, row)
            key = row["project"], row["case"]
            require(key not in assigned, "повтор назначения")
            assigned.add(key)
            proofs.append(proof)
        except ValueError as error:
            raise ValueError(f"{study}, строка {index + 1}: {error}") from error
    _STUDIES[study].check_groups(records)
    return proofs
