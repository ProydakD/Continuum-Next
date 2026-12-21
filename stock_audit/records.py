"""Типы данных: вход уже нормализован, время в UTC."""
from datetime import datetime
from typing import NamedTuple


Key = tuple[str, str]


class Event(NamedTuple):
    warehouse: str
    event_id: str
    sku: str
    occurred_at: datetime
    delta: int


class Count(NamedTuple):
    warehouse: str
    sku: str
    revision: int
    counted: int


class Difference(NamedTuple):
    warehouse: str
    sku: str
    expected: int | None
    counted: int | None
    variance: int | None
    status: str
