import json
from importlib import import_module

m = import_module("experiments.tide.131.run")
t = import_module("experiments.tide.132.run")
p = import_module("experiments.tide.133.run")
a = import_module("experiments.tide.136.run")

def color(batches, version, queries, detached=False):
    symbols = {}

    def paint(kind, value):
        return "v" + str(symbols.setdefault((kind, value), len(symbols)))

    twin = p.project(batches)
    anchor = paint("project", version)
    for src, dst in zip(batches, twin, strict=True):
        for row, clone in zip(src, dst, strict=True):
            for field, role in (("conditions", "env"), ("project_version", "project"), ("version", "source")):
                if field in row:
                    clone[field] = paint(role, row[field])
    if detached:
        symbols.clear()
    filters = [{k: paint({"conditions": "env", "version": "project"}[k], value)
                if k != "strict" else bool(value) for k, value in query.items()} for query in queries]
    return twin, anchor, filters


def crossed():
    return [a.chain() + [a.proof("a2", "A", "prod", project_version="v2"),
                         a.proof("b2", "B", "staging", project_version="v2")]]


filters = [{}, {"conditions": "prod"}, {"conditions": "staging"}, {"version": "v2"},
           {"conditions": "prod", "strict": True}, {"conditions": "else"}, {"version": "v1"}]


if __name__ == "__main__":
    report = []
    for sample in [a.fixture(), crossed()]:
        args = sample, "v1", filters
        expected = list(a.observe(*args))

        def errors(detach):
            actual = list(a.observe(*color(*args, detached=detach)))
            return sum(x != y for left, right in zip(expected, actual, strict=True)
                       for x, y in zip(left, right, strict=True))

        report.append(dict(expected=expected, joint=errors(False), detached=errors(True)))
    print(json.dumps(dict(results=report)))
