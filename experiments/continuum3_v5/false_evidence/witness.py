"""Вне бюджета участника: последовательные деревья различимости по сертификатам."""

import argparse
from collections import Counter, defaultdict
from pathlib import Path

from .ledger import Index, encode, read, require, write


def extend(proof):
    """Доказательство только для диагностики: обе неполные суммы вместе."""
    first, second = sorted(proof["after"])
    require(not proof["distinguishing"], "one query already sufficient")
    tree = []
    for node in proof["after"][first]:
        next_values = defaultdict(list)
        for i in node["worlds"]:
            next_values[proof["worlds"][i]["outcomes"][second]].append(i)
        leaves = []
        for value, members in sorted(next_values.items()):
            answers = {proof["worlds"][i]["answer"] for i in members}
            require(len(answers) == 1, "joint answer not proved")
            leaves.append(dict(reading=value, answer=answers.pop(), worlds=members))
        tree.append(dict(reading=node["reading"], next=second, leaves=leaves))
    return dict(first=first, branches=tree)


def inspect(root, dest):
    manifest = read(root / "manifest.json")
    blocks = manifest.get("blocks")
    folders = [root / "local" / key for key in blocks] if blocks else [root]
    dest.mkdir(parents=True)
    counts = Counter()
    with (dest / "witnesses.jsonl").open("xb") as stream:
        for folder in folders:
            with Index(folder / "private/certificates.jsonl") as entries:
                lock = read(folder / "manifest.json")["certificates"]
                require(entries.lock == lock, "certificate lock mismatch")
                for trial in entries.keys:
                    proof = entries[trial]["proof"]
                    pair = proof["indistinguishable_pair"]
                    if pair:
                        a, b = [proof["worlds"][i] for i in pair]
                        require(a["answer"] != b["answer"] and a["outcomes"] == b["outcomes"],
                                "not observationally equivalent")
                        example = dict(kind="indistinguishable", a=a, b=b)
                    elif proof["budget_only"]:
                        example = dict(kind="second_probe_required", tree=extend(proof))
                    elif not proof["worlds"]:
                        counts["empty"] += 1
                        continue
                    else:
                        require(proof["solvable"], "unclassified")
                        counts["solvable_visible"] += 1
                        continue
                    counts[example["kind"]] += 1
                    stream.write(encode(dict(trial=trial, **example)) + b"\n")
    require(sum(counts.values()) == 42 * manifest["projects"], "incomplete witness set")
    write(dest / "counts.json", counts)
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    print(inspect(args.input, args.out))
