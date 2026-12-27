import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from continuum_next.display import render_context


def task(t, count):
    claims = []
    for c in range(3):
        observations = [dict(id=f"e{t}{c}{i}", source="suite", revision=2,
                             active=i != 0, stance="supports") for i in range(count)]
        claims.append(dict(id=f"c{t}{c}", usable=c != 1, reasons=["stale"],
                           text="note", evidence=observations))
    return dict(task_id=f"t{t}", revision=3, relation="focus", status="active",
                version="1", version_fit="match", claims=claims, attempts=[],
                omitted_claims=0, omitted_attempts=0)


def measure(count):
    cards = [task(t, count) for t in range(4)]
    lines = render_context(dict(workspace="sample", cursor=1, truncated=False,
                                omitted_tasks=0, matches=cards)).splitlines()
    parents = {}
    task_line = claim_line = None
    for i, line in enumerate(lines):
        if line.startswith("Задача ·"):
            task_line = claim_line = None
        if line.startswith("t"):
            task_line = i
            claim_line = None
        if line.startswith("  c"):
            claim_line = i
        parents[i] = [p for p in (task_line, claim_line) if p is not None and p < i]
    result = {}
    for mode in ("plain", "pinned", "float"):
        seen = orphan = 0
        for i in range(len(lines)):
            above = parents[i]
            window = list(range(i, min(i + 6, len(lines))))
            if mode == "pinned" and task_line is not None:
                title = next((j for j in range(i, -1, -1) if lines[j].startswith("Задача ·")), None)
                if title is not None:
                    window = [title, title + 1] + [j for j in window if j > title + 1]
            elif mode == "float":
                window = above + window
            window = window[:6]
            for j in window:
                if lines[j].startswith("    +"):
                    seen += 1
                    orphan += not set(parents[j]).issubset(window)
        result[mode] = dict(seen=seen, orphan=orphan)
    return result


print(json.dumps({n: measure(n) for n in (1, 4, 9)}))
