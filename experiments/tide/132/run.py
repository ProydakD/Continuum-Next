import json
from importlib import import_module

m = import_module("experiments.tide.131.run")
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path("tests").resolve()))
from test_store import LedgerCases

cases = ["multihop_and_independent_branch", "withdraw_claim_and_observation",
         "select_deduplicates_shared_basis_and_omits_inactive_evidence",
         "alternatives_preserved_not_majority_vote"]


def capture(case):
    batches = []
    original = m.Store.checkpoint_task

    def observe(store, *args, **kwargs):
        result = original(store, *args, **kwargs)
        batches.append(kwargs["entries"])
        return result

    with patch.object(m.Store, "checkpoint_task", observe):
        LedgerCases("test_" + case).debug()
    return batches


def metrics(batches):
    from continuum_next.ledger import Ledger
    ledger = Ledger()
    results = []
    for i, batch in enumerate(batches):
        ledger.publish(batch, "a", i+3)
        packet = ledger.packet(dict(workspace="lab", id="task", revision=i+3, head="0"*64, version="v"))
        results.append([(r["state"], r["support_sources"], r["counter_sources"]) for r in packet["claims"]])
    return results


def check(codec):
    report = {}
    for case in cases:
        batches = capture(case)
        replica = codec(batches)
        left, right = metrics(batches), metrics(replica)
        report[case] = dict(steps=len(left), states=[list(x.values()) for x in m.replay(batches)] ==
                            [list(x.values()) for x in m.replay(replica)], exact=left == right)
    return report


if __name__ == "__main__":
    print(json.dumps(check(lambda batches: m.decode(m.encode(batches)))))
