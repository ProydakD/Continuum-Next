"""Независимые воспроизводимые потоки задания, имён и порядка."""

from copy import deepcopy
from random import Random


class Project:
    def __init__(self, study: str, split: str, seed: int, index: int):
        key = f"continuum.transfer/5:{study}:{split}:{seed}:{index}:"
        self.split = split
        self.random = Random(key + "world")
        self.order = Random(key + "order")
        self._names = Random(key + "names")
        self.project = self.uid()
        self.origin = self.uid()
        self._tokens: set[str] = set()

    def uid(self) -> str:
        return self._names.randbytes(16).hex()

    def token(self) -> str:
        # Короткие токены в посылке модели, уникальные внутри блока.
        while True:
            name = self._names.randbytes(5).hex()
            if name not in self._tokens:
                self._tokens.add(name)
                return name

    def row(self, visible: dict, private: dict, *, project: str | None = None) -> dict:
        # Мутация потребителем одного сценария не затрагивает соседний.
        return {
            "project": project or self.project,
            "case": self.uid(),
            "visible": deepcopy(visible),
            "private": {"origin": self.origin, **deepcopy(private)},
        }
