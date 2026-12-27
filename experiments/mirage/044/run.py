"""Synthetic paths only, no filesystem access."""
import json
import unicodedata
from itertools import product


def events(path):
    return " " in path, len(path.encode()) > 18, unicodedata.normalize("NFC", path) != path


def understudy(name):
    return "".join(" " if c == " " else "\u0301" if unicodedata.combining(c)
                   else "a" if c.isascii() else "ж" for c in name)


names = ["".join(parts) for parts in product(("bob", "pete", "миф", "空白"),
                                              ("", " "), ("ie", "e\u0301", "ки"))]


def measure(replace):
    matches = [0, 0, 0]
    leaked = same_length = complete = 0
    for name in names:
        double = replace(name)
        original = events(f"/home/{name}/out")
        replay = events(f"/home/{double}/out")
        for i, flag in enumerate(original):
            matches[i] += flag == replay[i]
        complete += original == replay
        leaked += any(n in double for n in names)
        same_length += len(name) == len(double)
    return dict(cases=len(names), exact=complete, by_check=matches, literal=leaked,
                same_length=same_length)


print(json.dumps(dict(constant=measure(lambda _: "user"), shape=measure(understudy))))
