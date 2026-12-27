"""Локальная оценка полезного текста, НЕ счётчик счёта/контекста модели."""
from functools import cache


@cache
def _encoding():
    import tiktoken

    return tiktoken.get_encoding("o200k_base")


def estimate(text: str) -> int:
    return len(_encoding().encode_ordinary(text))
