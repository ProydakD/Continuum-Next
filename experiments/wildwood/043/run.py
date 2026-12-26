import json
from collections import Counter
from math import factorial
import subprocess


def git(*args):
    return subprocess.check_output(["git", *args]).decode("utf-8").strip()


def tree(commit):
    entries = git("ls-tree", "-r", "-z", commit).split("\0")
    return {path: meta for row in entries if row for meta, path in [row.split("\t", 1)]}


joint = "6b84de25bb92531477651d9e277da05ca2185816"
parents = git("show", "-s", "--format=%P", joint).split()
ancestor = git("merge-base", "--octopus", *parents)
base, *peers = map(tree, [ancestor, *parents])


def changes(state):
    return {path for path in base.keys() | state.keys() if state.get(path) != base.get(path)}


unsure = object()
paths = set().union(*(changes(peer) for peer in peers))
decisions = {}
traffic = 0
for path in paths:
    votes = Counter(peer.get(path) for peer in peers)
    updates = votes.copy()
    updates.pop(base.get(path), None)
    traffic += updates.total()
    top, count = votes.most_common(1)[0]
    majority = top if 2 * count > len(peers) else unsure
    witness = next(iter(updates)) if len(updates) == 1 else unsure
    decisions[path] = majority, witness, votes


def assess(state):
    result = Counter()
    exceptions = []
    for path in paths | changes(state):
        expected = state.get(path)
        unchanged = base.get(path)
        if path not in paths:
            result["no_parent_changed"] += 1
        majority, witness, votes = decisions.get(path, (unchanged, unchanged, Counter({unchanged: len(peers)})))
        if witness != expected:
            exceptions.append(path)
        for key, answer in (("majority", majority), ("witness", witness)):
            result[key + "_abstain"] += answer is unsure
            result[key + "_wrong"] += answer is not unsure and answer != expected
            result[key + "_exact"] += answer == expected
        # Каждый родитель замыкает ровно (n-1)! перестановок.
        result["last_exact_across_orders"] += votes[expected] * factorial(len(peers) - 1)
        result["deletions"] += expected is None
        result["paths"] += 1
    result["last_mean_exact"] = result["last_exact_across_orders"] / factorial(len(peers))
    return dict(result, exceptions=sorted(exceptions))


following = "0902c09"
assert git("rev-parse", following + "^") == joint
print(json.dumps(dict(ancestor=ancestor, parents=len(peers), schedules=factorial(len(peers)),
                      updates=traffic, notices=len(paths) * len(peers),
                      merge=assess(tree(joint)), later=assess(tree(following)))))
