"""Точное покрытие положительными декартовыми произведениями без пересечений."""
import json
from functools import lru_cache
from itertools import product

cells = list(product(range(4), repeat=2))


def mask(predicate):
    return sum(1 << i for i, (x, y) in enumerate(cells) if predicate(x, y))


rectangles = [mask(lambda x, y: (a >> x) & (b >> y) & 1)
              for a, b in product(range(1, 16), repeat=2)]


@lru_cache(None)
def cut(area):
    if not area:
        return ()
    pivot = area & -area
    return min(((r,) + cut(area ^ r) for r in rectangles
                if r & pivot and r & area == r), key=len)


results = {}
for name, omit in {
    "row": lambda x, y: x == 0,
    "one": lambda x, y: x == y == 0,
    "diagonal": lambda x, y: x == y,
    "checker": lambda x, y: (x + y) % 2 == 0,
}.items():
    area = mask(lambda x, y: not omit(x, y))
    pieces = cut(area)
    rebuilt = 0
    for piece in pieces:
        assert not rebuilt & piece
        rebuilt |= piece
    results[name] = dict(singletons=area.bit_count(), tiles=len(pieces),
                         mismatches=(area ^ rebuilt).bit_count(), masks=pieces)
print(json.dumps(results))
