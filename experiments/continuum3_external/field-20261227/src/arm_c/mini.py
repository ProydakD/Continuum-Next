"""Миниатюра для проверки интерфейса; не относится к корпусу."""
def mini(count=8):
    rows = []
    for task in range(1, count + 1):
        snapshot = f"{task:016x}"
        base = dict(version=snapshot, scope="demo", revoked=False)
        nodes = [
            dict(**base, id="p", kind="probe", requires=[], text="value", saved="a", current="b" if task % 2 else "a"),
            dict(**base, id="m", kind="manifest", requires=["p"], text="client"),
            dict(**base, id="r1", kind="decision", requires=["p", "m"], text="apply"),
            dict(**base, id="r2", kind="decision", requires=["m"], text="compare"),
        ]
        rows.append(dict(family="demo", event=f"d{task}", split="dev", target="r1" if task % 2 else "r2",
                         graph=dict(snapshot=snapshot, scope="demo", roots=["r1", "r2"], nodes=nodes)))
    return rows
