import json
from subprocess import check_output

source = check_output(["git", "show", "3a726c1:continuum_next/brief.py"],
                      encoding="utf-8").splitlines()


def ink(line):
    return sum(1 << x for x, c in enumerate(line) if not c.isspace())


def project(rows):
    folded = [0] * 4
    for i, mask in enumerate(rows):
        folded[min(i % 8, 7 - i % 8)] |= mask
    return rows[:4], folded


original = list(map(ink, source))


def deletions():
    for i, line in enumerate(source):
        for j, c in enumerate(line):
            if c.isalpha():
                rows = original.copy()
                rows[i] = ink(line[:j] + line[j + 1:])
                yield rows


def swaps():
    for i in range(len(source) - 1):
        if source[i] != source[i + 1]:
            rows = original.copy()
            rows[i], rows[i + 1] = rows[i + 1], rows[i]
            yield rows


def detect(changes):
    top, fan = project(original)
    first = folded = total = 0
    for rows in changes:
        visible, shadow = project(rows)
        first += visible != top
        folded += shadow != fan
        total += 1
    return dict(first=first, folded=folded, total=total)


print(json.dumps(dict(deletions=detect(deletions()), swaps=detect(swaps()), lines=len(source))))
