from collections import Counter
from importlib import import_module
import json

paper = import_module("experiments.tide.064.run")

from itertools import combinations


def strip(history, path):
    counts = Counter(test for files, tests in history if path in files for test in tests)
    return {t: n/counts.total() for t, n in counts.items()}


if __name__ == '__main__':
    score = Counter()
    commits = set()
    for sha, files, tests, history in paper.issues():
        if not tests:
            continue
        for a, b in combinations(files, 2):
            if any(a in g and b in g for g, _ in history):
                continue
            left, right = strip(history, a), strip(history, b)
            if not left or not right:
                continue
            sums = {t: left.get(t, 0)+right.get(t, 0) for t in left.keys() | right.keys()}
            both = {t: 2*left[t]*right[t]/sums[t] for t in left.keys() & right.keys()}
            plain, alt = paper.top(sums)[0], paper.top(both or sums)[0]
            commits.add(sha)
            score.update(pairs=1, overlap=int(bool(both)), changed=int(plain != alt),
                         plain=int(plain in tests), alt=int(alt in tests))
    print(json.dumps(dict(score, commits=len(commits))))
