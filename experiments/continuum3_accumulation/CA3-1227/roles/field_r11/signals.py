"""Audit what the original test-edit signal actually classifies, without running any tests."""
from collections import Counter
from common import HERE, BASELINES, encode, fixtures, lines, save
from bench import verify_lock

verify_lock()
rows = lines("earlier_than_pr")[::-1]
labels = {r["rank"]:r for r in lines("screen",HERE) if r["rank"]}
observations = Counter()
for rank, c in enumerate(rows,1):
    if c["test_signal"] != "test_edit":
        continue
    observations["total"] += 1
    if all(p in fixtures(c) or p.startswith(BASELINES) for p in c["test_paths"]):
        observations["no_files_outside_examples_or_baselines"] += 1
    if labels[rank]["matched_names"]:
        observations["with_named_pair"] += 1
    elif all(p.startswith(BASELINES) for p in c["test_paths"]):
        observations["baselines_only"] += 1
    elif all(p in fixtures(c) or p.startswith(BASELINES) and p.endswith(".js") for p in c["test_paths"]):
        observations["examples_and_js_outputs_only"] += 1
save(HERE/"signals.json",encode(observations))
print(observations)
