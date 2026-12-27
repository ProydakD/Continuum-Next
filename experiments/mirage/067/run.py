import json
from ast import AsyncFunctionDef, FunctionDef, parse
from collections import defaultdict
from pathlib import Path


def variants(word):
    return {word} | {word[:i] + word[i+1:] for i in range(len(word))}


files = Path(__file__).resolve().parents[3].joinpath("continuum_next").glob("*.py")
names = sorted({f.name for path in files for f in parse(path.read_text(encoding="utf-8-sig")).body
                if isinstance(f, (FunctionDef, AsyncFunctionDef)) and not f.name.startswith("_")})


def radio(robust):
    codes = {name: name[:1] for name in names}
    while True:
        book = defaultdict(set)
        for name, code in codes.items():
            for message in variants(code) if robust else [code]:
                book[message].add(name)
        extend = {n for group in book.values() if len(group) > 1 for n in group if codes[n] != n}
        if not extend:
            break
        for n in extend:
            codes[n] = n[:len(codes[n])+1]
    # Оба приёмника рассматривают все допустимые потери.
    receiver = defaultdict(set)
    for n, code in codes.items():
        for msg in variants(code):
            receiver[msg].add(n)
    counts = [len(receiver[m]) for c in codes.values() for m in variants(c)]
    return dict(chars=sum(map(len, codes.values())), transmissions=len(counts),
                ambiguous=sum(k > 1 for k in counts), missed=counts.count(0))


print(json.dumps(dict(names=len(names), full=sum(map(len, names)),
                      control=radio(False), redundant=radio(True))))
