import json
import re
import subprocess

index = subprocess.check_output(["git", "show", "3a726c1:experiments/wildwood/INDEX.md"]).decode("utf8")
rows = re.findall(r"\[([^\]]+)\]\((\d{3})/REPORT\.md\)", index)
status = {int(n) - 1: label for label, n in rows}
assert sorted(status) == list(range(100))

from collections import Counter


def damage(slope, height, width):
    totals = Counter((i // 10, s) for i, s in status.items())
    worst = lost = cases = 0
    for y in range(11 - height):
        for x in range(11 - width):
            ids = [((r + slope * c) % 10) * 10 + c
                   for r in range(y, y + height) for c in range(x, x + width)]
            worst = max(worst, max(Counter(i // 10 for i in ids).values()))
            hidden = Counter((i // 10, status[i]) for i in ids)
            lost += sum(count == totals[k] for k, count in hidden.items())
            cases += 1
    return dict(cases=cases, lost=lost, worst=worst, groups=len(totals))


print(json.dumps({name: dict(spot=damage(s, 3, 3), stripe=damage(s, 1, 10))
                  for name, s in [("rows", 0), ("weave", 3)]}))
