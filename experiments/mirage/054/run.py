import json
import re
import subprocess

index = subprocess.check_output(["git", "show", "3a726c1:experiments/wildwood/INDEX.md"]).decode("utf8")
rows = re.findall(r"\[([^\]]+)\]\((\d{3})/REPORT\.md\)", index)
status = {int(n) - 1: label for label, n in rows}
assert sorted(status) == list(range(100))


def analyze(compact):
    moves = set()
    bound = pairs = 0
    for start in range(0, 100, 10):
        left, right = [[i for i in range(10) if status[start + i] == label]
                       for label in ("сигнал", "отклонён")]
        if not left or not right:
            continue
        if compact:
            left, right = range(len(left)), range(len(right))
        bound = max(bound, len(left), len(right))
        moves.update((i - j) % 10 for i in left for j in right)
        pairs += len(left) * len(right)
    return dict(bound=bound, pairs=pairs, positions=sorted(moves))


print(json.dumps(dict(original=analyze(False), compact=analyze(True))))
