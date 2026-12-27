from collections import Counter
from itertools import combinations
import re
import ast
import json
import subprocess

source = subprocess.check_output(["git", "show", "3a726c1:continuum_next/mcp_server.py"])
tree = ast.parse(source.decode("utf8"))

stop = set("the and that for with from are not this without before after only all its use".split())
docs = {}
for fn in ast.walk(tree):
    if isinstance(fn, ast.FunctionDef) and fn.name.startswith("continuum_"):
        content = ast.get_docstring(fn) or ""
        docs[fn.name] = set(re.findall(r"\b[a-z]{3,}\b", content.lower())) - stop

frequency = Counter(w for words in docs.values() for w in words)
rare = sum(any(frequency[w] == 1 for w in words) for words in docs.values())


def pairs(limit):
    possible = {k: list(combinations(sorted(w for w in words
                                            if frequency[w] >= 3 and len(w) <= limit), 2))
                for k, words in docs.items()}
    counts = Counter(pair for choices in possible.values() for pair in choices)
    hits = {k: [pair for pair in choices if counts[pair] == 1] for k, choices in possible.items()}
    return dict(covered=sum(bool(v) for v in hits.values()), unique_pairs=sum(map(len, hits.values())),
                missed=sorted(k.removeprefix("continuum_") for k, v in hits.items() if not v),
                examples={k: v[0] for k, v in sorted(hits.items()) if v and k.endswith(("brief", "context"))})


print(json.dumps(dict(documents=len(docs), empty=sum(not d for d in docs.values()), rare=rare,
                      common=pairs(max(map(len, frequency))), short=pairs(6))))
