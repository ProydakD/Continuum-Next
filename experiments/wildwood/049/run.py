import json
from itertools import permutations, product
from collections import Counter
import sys

sys.path.insert(0, "tests")
from test_270_planning import choose, packet, measurement


def run(rows):
    result = choose(current, *rows)
    return result["recommended"], {row["id"]: row["estimate"] for row in result["ranked"]}


def message(label, source):
    return packet("peer-" + label, measurement(label[0], label, source=source))


stats = Counter()
current = packet()
possible = {}
for copies in product((False, True), repeat=2):
    # В графе передачи второе сообщение можно создать или унаследовать.
    birth = {}
    for method, cloned in zip("ab", copies):
        birth[method + "1"] = "run-" + method + "1"
        birth[method + "2"] = birth[method + "1"] if cloned else "run-" + method + "2"
    originals = [message(root[-2:], root) for root in sorted(set(birth.values()))]
    expected, estimates = run(originals)
    possible[str(copies)] = dict(winner=expected, estimates=estimates)
    identities = {
        "local": {label: "worktree-" + label for label in birth},
        "content": {label: "same-hit-" + label[0] for label in birth},
        "birth": birth,
        # Первый найденный пересказ потерял происхождение.
        "orphan": dict(birth),
    }
    child = next((k for k in birth if k[-1] == "2" and birth[k].endswith("1")), None)
    if child:
        identities["orphan"][child] = "orphan-" + child
    else:
        del identities["orphan"]
    groups = {name: {k: message(k, v) for k, v in mapping.items()} for name, mapping in identities.items()}
    for order in permutations(birth):
        for name, messages in groups.items():
            winner, scores = run([messages[label] for label in order])
            stats[name + "_trials"] += 1
            stats[name + "_winner_errors"] += winner != expected
            stats[name + "_estimate_errors"] += scores != estimates
print(json.dumps(dict(metrics=stats, worlds=possible)))
