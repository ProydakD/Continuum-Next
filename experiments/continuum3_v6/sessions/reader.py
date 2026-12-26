"""Автономный имитатор. Получает только задание и ответы на собственные пробы."""

import json
import os
import re
import sys


def plan(view, demo, call):
    records = view["history"]
    names = []
    for obs in records:
        names.extend(re.findall(r"\blib\.([a-zA-Z_$][\w$]*)", obs["payload"]["probe"]))
    words = sorted(re.findall(r"[a-zA-Z][a-zA-Z0-9_]{3,}", view["requirement"]),
                   key=lambda word: -len(word))
    for query in dict.fromkeys(names + words):
        hits = call({"tool": "search", "text": query})
        if not hits:
            continue
        path = hits[0]
        text = call({"tool": "read", "path": path})
        if demo and " > " in text:
            call({"tool": "edit", "path": path, "text": text.replace(" > ", " >= ")})
            call({"tool": "test"})
            call({"tool": "submit"})
        return


def exchange(action):
    print(json.dumps(action, ensure_ascii=False), flush=True)
    return json.loads(sys.stdin.readline())


if __name__ == "__main__":
    task = json.loads(sys.stdin.readline())
    plan(task["view"], task["demo"], exchange)
    print(json.dumps({"done": True, "pid": os.getpid()}), flush=True)
