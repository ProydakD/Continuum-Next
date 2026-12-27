from importlib import import_module

lab = import_module("experiments.tide.161.run")
size, wire, show = lab.size, lab.wire, lab.show
why = import_module("experiments.tide.164.run")


def changed():
    with lab.TemporaryDirectory() as root:
        path = lab.Path(root) / "demo.db"
        first = lab.scenario(path)["task"]["id"]
        lab.export_scenario(path)
        reader = lab.Store(path, actor="Dana")
        query = "сверка задержка"
        before = reader.context(query, for_use=True)
        lab.Store(path, actor="Eve").claim_task(first, expected_revision=5)
        return before, reader.context(query, for_use=True), first


def addresses(obj):
    return [(card["task_id"], card["head"], row["id"])
            for card in obj["matches"] for row in card["claims"]]


if __name__ == "__main__":
    before, after, edited = changed()
    first, _ = why.preview.split(before)
    old, new = addresses(before), addresses(after)
    chains = why.chains(after)
    rows = lab.groups(after)[1]
    totals = []
    errors = 0
    delivered = 0
    for key in old:
        reply = [rows[i] for i in chains[new.index(key)]] if key in new else "refresh"
        expected = "refresh" if key[0] == edited else [
            lab.groups(before)[1][i] for i in why.chains(before)[old.index(key)]]
        errors += wire(reply) != expected
        delivered += reply != "refresh"
        totals.append(size(first) + size(key) + size(reply))
    show(dict(errors=errors, total=totals, delivered=delivered,
              wrong_position=sum(a != b for a, b in zip(old, new, strict=True)),
              global_delivered=len(old) if before["cursor"] == after["cursor"] else 0))
