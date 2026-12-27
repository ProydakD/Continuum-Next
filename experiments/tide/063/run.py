from collections import Counter, defaultdict
from subprocess import check_output
import json
import re


def git(*args):
    return check_output(['git', *args], encoding='utf-8', errors='replace')


def stream():
    history = git('log', '--first-parent', '-120', '--format=%%%H',
                  '--diff-merges=first-parent', '--no-renames', '-p', '-U0', '3013054',
                  '--', 'continuum_next/*.py', 'tests/test_*.py')
    for block in reversed(re.split(r'^%', history, flags=re.M)[1:]):
        files, stamps, tests = set(), set(), set()
        sha, diff = block.split('\n', 1)
        file = ''
        for line in diff.splitlines():
            if line.startswith('diff --git '):
                file = line.split(' b/')[-1]
                if file.startswith('tests/'):
                    tests.add(file)
                else:
                    files.add(file)
            if file in files and line.startswith('@@ ') and (m := re.search(r'def (\w+)', line)):
                stamps.add((file, m[1]))
        yield sha, sorted(files), sorted(stamps), sorted(tests)


def rank(memory, keys):
    counts = sum((memory[key] for key in keys), Counter())
    return sorted(counts, key=lambda test: (-counts[test], test))


if __name__ == '__main__':
    memory = defaultdict(Counter)
    stats = Counter()
    for i, (sha, files, stamps, tests) in enumerate(stream()):
        prev = rank(memory, files)[:1]
        alt = rank(memory, stamps)[:1] or prev
        if i >= 5 and tests and files:
            stats.update(total=1, plain=int(bool(set(prev) & set(tests))),
                         stamp=int(bool(set(alt) & set(tests))), changed=int(prev != alt))
        for key in files+stamps:
            memory[key].update(tests)
    print(json.dumps(stats))
