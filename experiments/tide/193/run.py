import json
from importlib import import_module

lab = import_module("experiments.tide.191.run")

def returns(checks, target):
    seen = {}
    last = None
    marks = []
    for c in checks:
        if c["target"] != target:
            continue
        value = c.get("sha256")
        if value and value in seen and last and last != value:
            marks.append(f'{target}: r{c["revision"]} SHA снова как r{seen[value]}')
        if value:
            seen[value] = c["revision"]
        last = value
    return marks


if __name__ == "__main__":
    checks = lab.history()[-1]["verifications"]
    hashes = [c["sha256"] for c in checks]
    marks = returns(checks, "ping")
    print(json.dumps(dict(prefix=returns(checks[:-1], "ping"), marks=marks,
                          same_ends=hashes[0] == hashes[-1], chars=sum(map(len, marks)),
                          raw_chars=sum(map(len, hashes)))))
