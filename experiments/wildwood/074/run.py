"""Исчерпывающий класс миров, а не модель частот реальных проектов."""
from collections import Counter, defaultdict
from itertools import product
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests"))
from test_273_pairs import current, link, packet
from test_273_history import TARGET, reading, plan
from continuum_next.planning import recommend


def choose(votes, sources):
    donors = []
    links = [link("now", "scan.b", "main")]
    for i, (hit, source) in enumerate(zip(votes, sources, strict=True)):
        name = f"donor.{i}"
        entries = reading("m", "b" if hit else "a", "yes" if hit else "no")
        for entry in entries:
            entry["source"] = f"instrument.{source}"
        donors.append(packet(name, [plan("m", "probe")], entries))
        links.append(link(name, "m", "main"))
    policy = dict(workspace="lab", task_id="now", scope="service", bindings=links, **TARGET)
    row = recommend(current(), history=donors, objective="note_rank", policy=policy,
                    compare_history=True, **TARGET)
    return row["recommended"], row["reason"]


def possible(hits, repeated, new):
    # Прототип воскрешает всех доноров из общей грамматики, не из их содержимого.
    for left, right in product((0, 1), repeat=2):
        if left + right == hits:
            yield left, choose([left, right, new], [0, 1, 0 if repeated else 2])


groups = defaultdict(Counter)
queries = abstentions = errors = worlds = 0
for a, b, src, hit in product([0, 1], [0, 1], range(3), [0, 1]):
    truth = choose([a, b, hit], [0, 1, src])
    summary = (a + b, src < 2, hit)
    groups[summary][truth] += 1
    alternatives = list(possible(*summary))
    options = {value for _, value in alternatives}
    if len(options) > 1:
        abstentions += 1  # если бы источник не ответил
        assert src < 2
        queries += 1
        witness = (a, b)[src]
        options = {value for vote, value in alternatives if vote == witness}
    errors += options != {truth}
    worlds += 1

print(json.dumps(dict(worlds=worlds, groups=len(groups), questions=queries,
                      offline_abstentions=abstentions, errors=errors,
                      no_query_error_floor=sum(sum(g.values()) - max(g.values()) for g in groups.values()),
                      ambiguous=[key for key, g in groups.items() if len(g) > 1])))
