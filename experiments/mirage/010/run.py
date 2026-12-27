from itertools import product
import ast
import json
import subprocess

source = subprocess.check_output(["git", "show", "3a726c1:continuum_next/mcp_server.py"])
tree = ast.parse(source.decode("utf8"))

names = [n.name for n in tree.body if isinstance(n, ast.ClassDef)]
beats = ["".join(w) for w in product("1234", repeat=4)]


def losses(w):
    return [w[:i] + w[i+1:] for i in range(len(w))]


chosen, seen = [], set()
for word in beats:
    if seen.isdisjoint(losses(word)):
        chosen.append(word)
        seen.update(losses(word))


def measure(words):
    book = dict(zip(names, words))
    scores = dict(assigned=len(book), unique=0, ambiguous=0, false_substitution=0, substitutions=0)
    for name, word in book.items():
        for short in losses(word):
            matches = [k for k, v in book.items() if short in losses(v)]
            scores["unique" if matches == [name] else "ambiguous"] += 1
        for i, old in enumerate(word):
            for new in "1234":
                if new != old:
                    scores["substitutions"] += 1
                    scores["false_substitution"] += word[:i] + new + word[i+1:] in book.values()
    return scores


print(json.dumps(dict(classes=len(names), greedy_capacity=len(chosen),
                      greedy=measure(chosen), ordinal=measure(beats),
                      matched_ordinal=measure(beats[:len(chosen)]))))
