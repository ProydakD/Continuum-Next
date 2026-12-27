import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from continuum_next.display import render_impact


def print_block(task_id, revision, count):
    claims = [dict(path=[f"claim-{i}"], before="use", after="recheck", accepted=False)
              for i in range(count)]
    task = dict(title="Сверка", task_id=task_id, revision=revision, observations=[], claims=claims)
    notice = dict(status="applied", workspace="lab", affected_tasks=1, changes=[], tasks=[task])
    _, block = render_impact(notice).split("\n\n")
    header, *rows = block.splitlines()
    title, owner, version = header.split(" · ")
    stamp = owner + "@" + version.split()[-1]
    return [header, *rows], [title, *(stamp + row for row in rows)]


def measure(count, ticket):
    size = restored = total = 0
    for task in ("audit-source", "audit-target", "audit-method"):
        for revision in (2, 3):
            block = print_block(task, revision, count)[ticket]
            size += len(("\n".join(block) + "\n").encode())
            for piece in block[1:]:
                total += 1
                stamp = piece.partition("  ")[0]
                restored += stamp.split("@") == [task, str(revision)]
    return dict(total=total, restored=restored, bytes=size)


print(json.dumps({n: dict(control=measure(n, False), ticket=measure(n, True)) for n in (2, 12)}))
