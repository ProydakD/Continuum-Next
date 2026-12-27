"""Воспроизводимые бланки, декодирование выполняется отдельно."""
from itertools import combinations
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "123"))
from cards import card, distance, order, tutorials


def forms():
    measurements = json.loads((HERE.parent / "121/result.json").read_text("utf-8"))
    options = combinations([r for r in measurements["rows"] if not r["abroad"]], 4)
    best = [p for p in options if distance(p) == 12 and sum(r["action"] == "use" for r in p) == 2]
    assert len(best) == 4
    treatment = tutorials()["r"]
    for seed, control in enumerate(best, 404):
        for label, rows in zip(("x", "y"), (treatment, control)):
            yield f"{label}{seed}", card(rows, seed), order(seed)


if __name__ == "__main__":
    for key, text, _ in forms():
        (HERE / f"{key}.txt").write_text(text, encoding="utf-8", newline="\n")
        print(key, text.split("результат:\n")[1].split("Теперь")[0].strip().replace("\n", " / "))
