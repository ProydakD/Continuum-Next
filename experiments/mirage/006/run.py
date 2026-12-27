import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
import ast
import re
from collections import Counter

tree = ast.parse((Path(__file__).resolve().parents[3] / "continuum_next/cli.py").read_text("utf-8"))
corpus = {}
for call in ast.walk(tree):
    if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            and call.func.attr == "add_parser" and call.args
            and isinstance(call.args[0], ast.Constant)):
        for kw in call.keywords:
            if kw.arg == "help" and isinstance(kw.value, ast.Constant):
                corpus[call.args[0].value] = re.findall("[а-яё]+", kw.value.value.lower())
windows = [(name, words[i:i+3]) for name, words in corpus.items() for i in range(len(words)-2)]


def measure(unknown):
    result = Counter()
    for source, window in windows:
        vocabulary = sorted({w for name, words in corpus.items() if name != source for w in words})
        for i in range(3):
            for replacement in ["?"] if unknown else vocabulary:
                if replacement == window[i]:
                    continue
                query = window[:i] + [replacement] + window[i+1:]
                result["cases"] += 1
                exact, near = set(), set()
                for name, phrase in windows:
                    diff = sum(a != b for a, b in zip(query, phrase))
                    if diff == 0:
                        exact.add(name)
                    if diff <= 1:
                        near.add(name)
                for mode, matches in [("exact", exact), ("near", near)]:
                    result[mode + "_correct"] += matches == {source}
                    result[mode + "_wrong"] += len(matches) == 1 and source not in matches
    return result


print(json.dumps(dict(commands=len(corpus), short=sorted(k for k, v in corpus.items() if len(v) < 3),
                      windows=len(windows), unknown=measure(True), known=measure(False))))
