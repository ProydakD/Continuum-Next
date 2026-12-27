import json
from pathlib import Path
from tempfile import TemporaryDirectory


def transfer(root, order, move, reuse):
    inbox = root / "in"
    payload = b"task 8" * 512
    inbox.write_bytes(payload)
    tickets = {name: inbox for name in order}
    successful = copied = stale = 0
    peak = 1
    for i, name in enumerate(order):
        target = root / name
        try:
            if move:
                tickets[name].rename(target)
            else:
                copied += target.write_bytes(tickets[name].read_bytes())
                peak = max(peak, len(list(root.iterdir())))
                inbox.unlink()
        except FileNotFoundError:
            continue
        successful += 1
        stale += target.read_bytes() != payload
        peak = max(peak, len(list(root.iterdir())))
        if reuse and i == 0:
            inbox.write_bytes(b"task 9")
    return dict(successful=successful, peak=peak, wrong_task=stale, copy_bytes=copied)


cases = {}
for mode in ("rename", "copy"):
    for order, reuse in [("ab", False), ("ba", False), ("ab", True)]:
        with TemporaryDirectory() as folder:
            cases[f"{mode}-{order}-{reuse}"] = transfer(Path(folder), order, mode == "rename", reuse)
print(json.dumps(cases))
