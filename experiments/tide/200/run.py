import json
from importlib import import_module

lab = import_module("experiments.tide.191.run")

from pathlib import Path
from tempfile import TemporaryDirectory
from examples import planning_session as bench

subtitles = import_module("experiments.tide.199.run").subtitles
trail = import_module("experiments.tide.192.run").trail


def replay():
    with TemporaryDirectory() as folder:
        root = Path(folder) / "stand"
        uid, prior, _ = bench.prepare(root)
        store = bench.journal(root)
        rev = bench.record(store, uid, 3, bench.measure(root, "north") + bench.measure(root, "south"))
        rev = bench.record(store, uid, rev, bench.measure(root, "west"))
        store.finish_task(uid, "Готово", conclusions=["west"], expected_revision=rev, **bench.TARGET)
        frames = [store.handoff(uid, revision=r) for r in range(3, rev + 2)]
        other = store.handoff(prior, revision=3)
        (root / "west").write_bytes(b"0")
        return store.handoff(uid), frames, other


def screen(now, frames, key, command):
    title = "Сейчас (предпросмотр): " + subtitles(now)
    task = now["task"]
    if not frames or frames[-1]["task"]["head"] != task["head"]:
        return title + "\nНет конца истории"
    expected = task["revision"] - len(frames) + 1
    for rev, frame in enumerate(frames, expected):
        if frame["task"]["id"] != task["id"] or frame["task"]["revision"] != rev:
            return title + "\nРазрыв истории"
    if command == "лента":
        detail = "Журнал: " + lab.pulse(frames, key)
    elif command == "блокировки":
        detail = trail(now, key) or "Нет прямых blocked_by"
    elif command in [p["task"]["revision"] for p in frames]:
        frame = frames[command - expected]
        detail = f'Журнал r{command}: {key} — ' + lab.claims(frame).get(key, {}).get("state", "?")
    else:
        detail = "Команды: лента, блокировки или номер кадра"
    return title + "\n" + detail


if __name__ == "__main__":
    now, frames, other = replay()
    screens = [screen(now, frames, "west", c) for c in ("лента", "блокировки", 3, 5, 6, "?")]
    denied = [screen(now, f, "west", "лента") for f in (frames[:1] + frames[2:], [other, *frames[1:]])]
    print(json.dumps(dict(example=screens[0], details=[s.splitlines()[-1] for s in screens[1:]],
                          denied=[s.splitlines()[-1] for s in denied],
                          html_warning="Не применять" in lab.report(now),
                          warned=sum("Не применять" in s for s in screens + denied),
                          max_chars=max(map(len, screens + denied)),
                          head_matches=now["task"]["head"] == frames[-1]["task"]["head"]), ensure_ascii=False))
