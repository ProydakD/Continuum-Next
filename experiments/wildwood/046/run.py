import json
from collections import Counter
from itertools import permutations
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from continuum_next import Store
from continuum_next.suggestions import suggest


fixture = json.loads(subprocess.check_output([
    "git", "show", "6b84de25bb92531477651d9e277da05ca2185816:examples/suggestions-benchmark.json"]))
rename = fixture["cases"][-1]
unrelated = fixture["cases"][3]
other = unrelated["signals"][3]
signals = [*rename["signals"], other, dict(other, source=rename["signals"][0]["source"])]
expected = {i: (kind, targets) for i, kind, targets in rename["manual"]}
expected[2] = tuple(unrelated["manual"][-1][1:])
# Владелец передал явную привязку только для первого сигнала.
declaration = {0: rename["manual"][0][2][0]}


def preview(order, binding):
    inputs = [dict(signals[i], claim=binding[i]) if i in binding else signals[i] for i in order]
    result = suggest(store, task, inputs)
    labels = {}
    created = {}
    for item in result["candidates"]:
        index = order[item["signal"]]
        for entry in item["entries"]:
            if entry["kind"] == "claim":
                created[entry["id"]] = "new:" + entry.get("test", entry["text"])
        end = item["entries"][-1]
        targets = end["requires"] if end["kind"] == "claim" else [end["claim"]]
        labels[index] = (item["type"], sorted(created.get(k, k) for k in targets))
    return labels


def meeting(order, binding):
    # Один уровень зависимостей. Спорные публикаторы тоже не склеиваются в одну публикацию.
    addresses = Counter((signals[i]["source"], signals[i]["conditions"]) for i in order)
    queue = []
    for i in order:
        msg = signals[i]
        if all(addresses[s, msg["conditions"]] == 1 for s in [msg["source"], *msg.get("inputs", [])]):
            queue.append(i)
    queue.sort(key=lambda i: "inputs" in signals[i])
    return preview(queue, binding)


stats = Counter()
with TemporaryDirectory() as work:
    store = Store(Path(work) / "panel.db", actor="pilot")
    task = store.create_task("Экспорт", "Проверка", "Передача", version=fixture["version"])["id"]
    store.claim_task(task, expected_revision=1)
    store.checkpoint_task(task, "Сверить", "Разметка", expected_revision=2, entries=fixture["entries"])
    before = store.audit()
    for order in permutations(range(3)):
        stats["clean"] += 1
        separate = {i: label for idx in order for i, label in preview([idx], declaration).items()}
        for name, result in (("separate", separate), ("arrival", preview(order, declaration)),
                             ("meeting", meeting(order, declaration)), ("no_owner", meeting(order, {}))):
            stats[name + "_exact"] += result == expected
            stats[name + "_wrong_or_missing"] += sum(result.get(i) != value for i, value in expected.items())
    for order in permutations(range(4)):
        stats["ambiguous"] += 1
        result = meeting(order, declaration)
        stats["unsafe_dependency"] += 1 in result
        stats["independent_preserved"] += result.get(2) == expected[2]
    assert before == store.audit()
print(json.dumps(stats))
