"""Совместимость по поведению: малые экзамены и другие, более длинные истории."""
from collections import Counter
import io
from itertools import permutations, product
import json
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, "tests")
from test_273_pairs import current, Sample, pairwise, packet, link, TARGET, plan, reading, fact


def challenge(peers, foreign):
    entries, designs = [], []
    mapping = [link("now", "scan.b", "main")]
    for item in peers:
        designs.append(plan(item.key, item.signature))
        if item.method:
            mapping.append(link("past", item.key, item.method))
        yes = item.excluded == "a"
        entries.extend(reading(item.key, "b" if yes else "a", "yes" if yes else "no"))
    if foreign:
        entries.append(fact("stage", "a", "contradicts", conditions="stage"))
    policy = dict(workspace="lab", task_id="now", scope="service", bindings=mapping, **TARGET)
    return dict(history=[packet("past", designs, entries)], objective="note_rank", policy=policy, **TARGET)


def consult(commit, inputs):
    # Фиксированные архивы, единственный вход — одни и те же пакеты JSON.
    raw = subprocess.check_output(["git", "archive", "--format=zip", commit, "continuum_next"])
    with tempfile.TemporaryDirectory() as work:
        with zipfile.ZipFile(io.BytesIO(raw)) as snapshot:
            snapshot.extractall(work)
        program = """import json, sys
sys.path.insert(0, '.')
from continuum_next.planning import recommend
now, cases = json.load(sys.stdin)
print(json.dumps([recommend(now, **case)["recommended"] for case in cases]))
"""
        return json.loads(subprocess.check_output([sys.executable, "-IBS", "-c", program],
                                                  cwd=work, input=inputs))


def negotiate(delegates, testing, skip=None):
    stats = Counter()
    for order in permutations(delegates):
        passed = [name for name in order
                  if all(outputs[name][j] == target[j] for j in range(size) if j != skip)]
        for i in testing:
            everyone = [outputs[name][i] for name in order]
            approved = [outputs[name][i] for name in passed]
            for scheme, votes in (("exam", approved), ("consensus", everyone), ("majority", everyone)):
                total = len(votes)
                if total:
                    choice, count = Counter(votes).most_common(1)[0]
                    if (2 * count > total if scheme == "majority" else count == total):
                        # None — реальное решение планировщика, а не отсутствие кворума.
                        stats[scheme + ("_correct" if choice == target[i] else "_errors")] += 1
                        continue
                stats[scheme + "_defer"] += 1
            stats["trials"] += 1
    return stats


exam = []
for method, foreign in product((None, "main", "other"), (True, False)):
    peers = [Sample("first", "main", "scan", "ab", "a"), Sample("second", method, "scan", "ab", "b")]
    exam.append(challenge(peers, foreign))
size = len(exam)
holdout, reference = [], []
variants = list(product((None, "main", "other"), ("scan", "renamed"), "ab"))
for side, middle, last in product("ab", variants, variants):
    trio = [Sample("first", "main", "scan", "ab", side),
            Sample("second", *middle[:2], "ab", middle[2]),
            Sample("third", *last[:2], "ab", last[2])]
    holdout.append(challenge(trio, True))
    reference.append(pairwise(trio)[2])
inputs = json.dumps([current(), exam + holdout]).encode("ascii")
releases = ("ea53997f8229495e4e451885190898b392210423", "81cf4bb6958ddf4a486e9e413508d943795e192f",
            "6d36dfa9293d495aede29a0e634b3e2f33cb194d", "f61f5d34e91d71d1543741b20d8e60582f91e470")
outputs = {name: consult(name, inputs) for name in releases}
target = consult("e80a19d45e7eb390ac9c3c0a2fac820bc17e980e", inputs)
tests = range(size, len(target))
# Разведочная проверка хрупкости экзамена без последнего предшественника.
lost = [negotiate(releases[:-1], tests, skip=j)["exam_errors"] for j in range(size)]
print(json.dumps(dict(errors_if_one_question_lost=lost, exam=size, holdout=len(holdout),
                      target_errors=sum(a != b for a, b in zip(target[size:], reference, strict=True)),
                      target_exam=target[:size], exam_responses={k: v[:size] for k, v in outputs.items()},
                      accepted=[name for name in releases if outputs[name][:size] == target[:size]],
                      errors_by_peer={k: sum(v[i] != target[i] for i in tests) for k, v in outputs.items()},
                      all=negotiate(releases, tests), without_latest=negotiate(releases[:-1], tests))))
