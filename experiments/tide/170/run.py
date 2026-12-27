from importlib import import_module

lab = import_module("experiments.tide.161.run")
size, wire, show = lab.size, lab.wire, lab.show
from continuum_next.demo import impact_scenario


def fold(values):
    keys = [lab.canonical(x) for x in values]
    mode, count = lab.Counter(keys).most_common(1)[0]
    if count == len(values):
        return ["=", values[0]]
    choices = [["*", values], ["!", lab.json.loads(mode),
                              {str(i): x for i, x in enumerate(values) if keys[i] != mode}]]
    if all(isinstance(v, dict) for v in values):
        common = set.intersection(*(set(v) for v in values))
        if common:
            fields = {k: fold([v[k] for v in values]) for k in sorted(common)}
            extras = [{k: v[k] for k in v.keys() - common} for v in values]
            choices.append(["d", fields, fold(extras)] if any(extras) else ["d", fields])
    if all(isinstance(v, list) for v in values) and len({len(v) for v in values}) == 1:
        choices.append(["l", [fold(list(col)) for col in zip(*values)]])
    return min(choices, key=size)


def unfold(tree, i):
    tag, body, *rest = tree
    if tag == "=":
        return wire(body)
    if tag == "*":
        return wire(body[i])
    if tag == "!":
        return wire(rest[0].get(str(i), body))
    if tag == "l":
        return [unfold(child, i) for child in body]
    if tag == "d":
        extra = unfold(rest[0], i) if rest else {}
        return {**extra, **{k: unfold(v, i) for k, v in body.items()}}
    raise ValueError(tag)


def measure(obj):
    packet = dict(obj)
    cards = packet.pop("matches")
    encoded = [packet, len(cards), fold(cards)]
    result, count, tree = wire(encoded)
    result["matches"] = [unfold(tree, i) for i in range(count)]
    return dict(cards=count, compact=size(lab.compact_context(obj)), template=size(lab.encode(obj)),
                worlds=size(encoded), actions=dict(lab.Counter(row["action"] for row in lab.groups(obj)[1])),
                loss=int(lab.canonical(result) != lab.canonical(obj)))


if __name__ == "__main__":
    with lab.TemporaryDirectory() as root:
        path = lab.Path(root) / "demo.db"
        demo = impact_scenario(path)
        reader = lab.Store(path, actor="Dana")
        show({key: measure(reader.context(task_id=demo[key], for_use=True))
              for key in ("task_id", "control_id")})
