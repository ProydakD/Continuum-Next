"""Опциональный локальный советник Transfer5. Импорт не обращается к сети."""

from .protocol import Adviser, Candidate, Snapshot, eligible

__all__ = ["Adviser", "Candidate", "Snapshot", "eligible"]
