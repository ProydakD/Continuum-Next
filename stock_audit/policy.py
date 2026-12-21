"""Правила сверки склада, редакция 2."""
from collections import Counter
from datetime import datetime
from typing import Iterable

from records import Count, Difference, Event, Key


def balances(events: Iterable[Event], cutoff: datetime) -> dict[Key, int]:
    totals = Counter()
    seen: dict[tuple[str, str], Event] = {}
    for event in events:
        if event.occurred_at > cutoff:
            continue
        identity = event.warehouse, event.event_id
        if identity in seen:
            if seen[identity] != event:
                raise ValueError(f"Противоречивое движение {event.event_id} на складе {event.warehouse}")
            continue
        seen[identity] = event
        totals[event.warehouse, event.sku] += event.delta
    return dict(totals)


def quantities(counts: Iterable[Count]) -> dict[Key, int]:
    readings: dict[tuple[Key, int], int] = {}
    latest: dict[Key, Count] = {}
    for count in counts:
        key = count.warehouse, count.sku
        # Конфликт в любой ревизии важен, даже если уже есть более новая.
        previous = readings.setdefault((key, count.revision), count.counted)
        if previous != count.counted:
            raise ValueError(
                f"Разные замеры {count.warehouse}/{count.sku} в ревизии {count.revision}"
            )
        if key not in latest or count.revision > latest[key].revision:
            latest[key] = count
    return {key: count.counted for key, count in latest.items()}


def differences(expected: dict[Key, int], counted: dict[Key, int]) -> list[Difference]:
    result = []
    for key in sorted(expected.keys() | counted.keys()):
        balance = expected.get(key)
        reading = counted.get(key)
        variance = None
        if reading is None:
            status = "uncounted"
        elif balance is None:
            status = "unexpected"
        else:
            variance = reading - balance
            status = "shortage" if variance < 0 else "surplus" if variance > 0 else "ok"
        result.append(Difference(*key, balance, reading, variance, status))
    return result
