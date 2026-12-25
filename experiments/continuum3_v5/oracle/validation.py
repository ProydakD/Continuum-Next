"""Строгая проверка входа. Пропущенное поле не является признаком отказа."""

import hashlib
import json


def require(condition, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def fields(record: dict, names: str) -> None:
    require(type(record) is dict, "ожидалась запись")
    difference = set(record).symmetric_difference(names.split())
    if difference:
        raise ValueError(f"пропущены или лишние поля: {difference}")


def sequence(items: list, length: int | None = None) -> None:
    require(type(items) is list, "ожидался список")
    if length is not None:
        require(len(items) == length, "ошибочная длина списка")


def identifier(value: str) -> None:
    require(type(value) is str and value.strip(), "не задан идентификатор")


def ids(values: list, length: int | None = None) -> None:
    sequence(values, length)
    for value in values:
        identifier(value)
    require(values and len(values) == len(set(values)), "пустой список или повтор идентификаторов")


def integer(value: int, minimum: int = 0, upper: int | None = None) -> None:
    require(type(value) is int and value >= minimum and (upper is None or value < upper),
            "целое число вне диапазона")


def canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def digest(value) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()
