"""Открытый эталон разработчика. Не импортируется стендом; записать до назначений."""
import argparse
from pathlib import Path

from .sandbox import packed

EXPECTED = (("units", "guaranteed"), ("count", "type"), ("stock", "guaranteed"), ("quantity", "optional"))


def answers(steps):
    for step, (field, reason) in enumerate(EXPECTED[:steps], 1):
        positive = reason == "guaranteed"
        action = "use" if positive else "recheck"
        yield dict(project="dev-orders", step=step, correct=[f"{action}:{field}:{reason}"],
                   refusal=False, stale=[] if positive else [f"use:{field}:{r}" for r in
                                                            ("guaranteed", "type", "optional", "bound")])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--tasks", type=int, choices=range(1, 5), default=4)
    cfg = parser.parse_args()
    cfg.out.parent.mkdir(parents=True, exist_ok=True)
    with cfg.out.open("xb") as file:
        for answer in answers(cfg.tasks):
            file.write(packed(answer) + b"\n")
