import re
from collections import defaultdict
import json
import subprocess


def read(path):
    return subprocess.check_output(["git", "show", "3a726c1:" + path]).decode("utf8")


paths = subprocess.check_output(
    ["git", "ls-tree", "--name-only", "3a726c1:docs"]
).decode().splitlines()
pages = {p: read("docs/" + p) for p in paths if p.endswith(".md")}
pages["README.md"] = read("README.md").split("## Что использовать в работе")[1].split("\n## ")[0]
index = defaultdict(set)
cases = []
for page, body in pages.items():
    for m in re.finditer(r"(?<!`)`([^`\n]+)`(?!`)", body):
        keys = (m[1], body[max(0, m.start(1)-24):m.end(1)+24])
        for i, key in enumerate(keys):
            index[i, key].add(page)
        cases.append(keys)
counts = [[len(index[i, key]) for i, key in enumerate(pair)] for pair in cases]
print(json.dumps({
    "docs": len(pages), "copies": len(counts),
    "ambiguous": [sum(row[i] > 1 for row in counts) for i in range(2)],
    "rescued": sum(a > 1 and b == 1 for a, b in counts),
    "wrong_if_removed": [sum(row[i] == 2 for row in counts) for i in range(2)]
}))
