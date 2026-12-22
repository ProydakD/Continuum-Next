"""Смена доказательства родителя между тремя независимыми публикациями."""
import json
from pathlib import Path
import tempfile

from continuum_next import Store


def support(key):
    return dict(kind="evidence", id=key, source=key, claim="calibrated", stance="supports",
                conditions="lab", text="calibration log", version="1")


def trial(extra_at_start, withdraw):
    with tempfile.TemporaryDirectory() as work:
        db = Path(work) / "trial.db"
        source = Store(db, actor="author", strict=True)
        task = source.create_task("Meter", "Check", "Measure", version="v1")["id"]
        source.claim_task(task, expected_revision=1)
        entries = [dict(kind="claim", id="calibrated", text="Calibration"), support("a")]
        if extra_at_start:
            entries.append(support("a2"))
        entries += [dict(kind="claim", id="reading", text="Measurement", requires=["calibrated"]),
                    {**support("b"), "claim": "reading", "text": "reading at 12:00"}]
        source.finish_task(task, "result", expected_revision=2, entries=entries, conclusions=["reading"])
        opts = dict(kind="constraint", scope="client", source="b", version="1", conditions="lab",
                    reason="measurement", expected_revision=0)
        publisher = Store(db, actor="publisher", strict=True)
        rule = publisher.publish_rule("inner", "Use reading", origin_task=task, origin_evidence="b", **opts)
        publisher.publish_rule("outer", "Forward", origin_task=rule["id"], origin_evidence="primary", **opts)
        source.reopen_task(task, "new measurement", "check", expected_revision=3)
        source.claim_task(task, expected_revision=4)
        revisions = [support("a3")]
        if withdraw:
            revisions.append(dict(kind="withdraw", target="a", reason="retired sensor"))
        source.checkpoint_task(task, "check", "updated", expected_revision=5, entries=revisions)
        reader = Store(db, actor="consumer", strict=True, create=False)
        anchor = reader.audit()
        trace = reader.rule_trace("outer", version="v1", conditions="lab")
        if reader.audit() != anchor:
            raise ValueError("reading changed the journal")
        return {"local": [step["usable"] for step in trace["steps"]],
                "with_origin": trace["usable_with_origin"], "shared_support": extra_at_start or not withdraw}


def measure():
    return {f"extra={extra},withdraw={withdraw}": trial(extra, withdraw)
            for extra in (False, True) for withdraw in (False, True)}


if __name__ == "__main__":
    print(json.dumps(measure()))
