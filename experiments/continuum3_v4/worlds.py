"""Синтетические проекты стенда. Участник получает только срезы по WORLDS.md."""

from dataclasses import dataclass
from random import Random


@dataclass(frozen=True)
class WorldKey:
    direction: str
    phase: str
    seed: int
    index: int

    def rng(self, channel: str, *, block: int | None = None) -> Random:
        # Общие перестановки плана обособлены от независимых опытов.
        unit = f"project:{self.index}" if block is None else f"block:{block}"
        return Random(f"continuum.transfer/4:{self.direction}:{self.phase}:{self.seed}:{unit}:{channel}")

    def family(self, opened: str, checked: str, held: str) -> str:
        return {"open": opened, "check": checked, "final": held}[self.phase]


def labels(rng: Random, prefix: str, count: int) -> list[str]:
    return [f"{prefix}{n}" for n in rng.sample(range(100, 1000), count)]


def generate(direction: str, phase: str, seed: int, index: int) -> tuple[dict, dict]:
    """Вернуть новый пакет предъявлений и отдельное состояние исполнителя."""
    if phase not in ("open", "check", "final") or direction not in ("I", "II", "III", "IV", "V"):
        raise ValueError("unknown phase or direction")
    if type(seed) is not int or type(index) is not int or index < 0:
        raise ValueError("integer seed and nonnegative project index required")
    key = WorldKey(direction, phase, seed, index)
    if direction in ("I", "II"):
        from .worlds_probes import pilot, synthesis

        make = synthesis if direction == "I" else pilot
    elif direction in ("III", "IV"):
        from .worlds_streams import adaptation, trajectory

        make = trajectory if direction == "III" else adaptation
    else:
        from .worlds_transfer import transfer

        make = transfer
    public, private = make(key)
    public["direction"] = direction
    public["project"] = f"w{key.rng('project-id').getrandbits(96):024x}"
    return public, private
