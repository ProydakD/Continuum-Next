import json
from collections import Counter
from pathlib import PurePosixPath
from subprocess import check_output

paths = check_output(["git", "ls-tree", "-r", "--name-only", "3a726c1", "continuum_next"],
                     encoding="utf-8").splitlines()
modules = [PurePosixPath(path).stem for path in paths if path.endswith(".py")]


def trial(width, levels):
    tags = {name: [ord(c) % levels for c in name.ljust(width)[:width]] for name in modules}
    sockets = {name: [levels - 1 - n for n in tag] for name, tag in tags.items()}
    result = Counter(correct=0, wrong=0, ties=0)
    for name, original in tags.items():
        for i in range(width):
            tag = original.copy()
            tag[i] += 1 if tag[i] < levels - 1 else -1
            gaps = {other: sum(abs(a + b - levels + 1) for a, b in zip(tag, socket))
                    for other, socket in sockets.items()}
            least = min(gaps.values())
            matches = [other for other in gaps if gaps[other] == least]
            result["ties" if len(matches) > 1 else "correct" if name in matches else "wrong"] += 1
    return dict(result, accuracy=round(result["correct"] / result.total(), 4))


print(json.dumps(dict(names=len(modules), prefix=trial(4, 16), edge=trial(8, 4))))
