import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path("tests").resolve()))
from test_270_planning import choose, packet, measurement, withdraw

# Каждый элемент — отдельная прошлая задача. Дубли разрешены между задачами.
sources = ["a", "a", "b", "b", "c", "d", "e"]
votes = [True] * 5 + [False] * 2
now = packet()
history = []
for i, (source, hit) in enumerate(zip(sources, votes)):
    observation = measurement("b", str(i), source=source, hit=hit)
    history.append([packet("past" + str(i), observation, *tail)
                    for tail in ([], [[withdraw("try-" + str(i))]])])


def world(mask):
    return choose(now, *(pair[mask >> i & 1] for i, pair in enumerate(history)))["recommended"]


def control(mask):
    live = {s: votes[i] for i, s in enumerate(sources) if not mask >> i & 1}
    return "read-b" if 2 * sum(live.values()) > len(live) else "read-a"


def study(width):
    truth = {mask: world(mask) for mask in range(1 << width)}
    flips = [mask for mask, label in truth.items() if label != truth[0]]
    cuts = [mask for mask in flips if not any(sub != mask and sub & mask == sub for sub in flips)]
    singles = [mask for mask in cuts if mask.bit_count() == 1]

    def errors(memory):
        return [mask for mask, label in truth.items()
                if any(cut & mask == cut for cut in memory) != (label != truth[0])]

    mistakes = errors(cuts)
    return dict(worlds=len(truth), frozen_errors=len(flips), singleton_errors=len(errors(singles)),
                cuts=cuts, closure_errors=len(mistakes), first_error=next(iter(mistakes), None),
                group_errors=sum(control(m) != y for m, y in truth.items()))


print(json.dumps(dict(positive=study(5), mixed=study(7))))
