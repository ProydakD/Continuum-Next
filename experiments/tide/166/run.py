from importlib import import_module

lab = import_module("experiments.tide.161.run")
size, wire, show = lab.size, lab.wire, lab.show
address = import_module("experiments.tide.165.run")
preview = address.why.preview


def views():
    with lab.TemporaryDirectory() as root:
        path = lab.Path(root) / "demo.db"
        lab.scenario(path)
        lab.export_scenario(path)
        reader = lab.Store(path, actor="Dana")
        return [reader.context("сверка задержка", for_use=True, conditions=name)
                for name in ("local", "remote")]


def actions(obj):
    return {key: row["action"] for key, row in zip(address.addresses(obj), lab.groups(obj)[1], strict=True)}


if __name__ == "__main__":
    before, after = views()
    first, second = [preview.split(obj)[0] for obj in (before, after)]
    old = actions(lab.decode(wire(first)[1]))
    current = actions(after)
    assert old.keys() == current.keys()
    delta = {str(i): current[key] for i, key in enumerate(old) if old[key] != current[key]}
    reply = ["actions_only", after["conditions"], delta]
    for index, value in wire(reply)[2].items():
        old[list(old)[int(index)]] = value
    show(dict(stale_by_head=len(delta), transitions=delta,
              bytes=size(first) + size(reply), resend=size(first) + size(second),
              loss=sum(old[key] != current[key] for key in current)))
