"""Лабораторный стенд A, без вызова моделей и записи в Store."""
from .evidence import ARMS, CANDIDATE, REPEATS, SEED, fit
from .session import advance, begin
from .scoring import estimate
from .report import choose_control, export
