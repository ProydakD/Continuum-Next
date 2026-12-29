"""Independent static accounting for retained parent tests, old suites and vectors."""
import re
from p05_scope import FIELD, CASES, HERE, lines, locked, load_material, verified, encode, demand, put, digest, oid
import json


def condensed(text):
    for old, new in ((r"\n", "\n"), (r"\t", "\t"), (r"\r", "\r"), (r"\"", '"'), (r"\'", "'")):
        text = text.replace(old, new)
    return re.sub(r"\s+", "", text).replace('"', "'")


def structural():
    compatible = {r["id"]: r for r in lines(FIELD / "compatible.jsonl")}
    material = lines(HERE / "inventory.jsonl")
    prior = {}
    counts = []
    for e, item in zip(locked(), material, strict=True):
        step, key = e["step"], e["key"]
        card, root, meta = load_material(e)
        registered = compatible[key]["public"]
        descriptor = json.loads(verified(CASES / registered["descriptor"], registered["descriptor_sha256"]))
        replay = json.loads(verified(FIELD / registered["path"], registered["sha256"]))
        answer, = [r["answer"] for r in replay["records"] if r["descriptor"] == registered["descriptor_sha256"]]
        job = meta["check"]["admission"]
        demand(item["step"] == step and registered["parent_ok"] and
               answer == {"failed": 0, "run": registered["count"]} and
               descriptor["pre"] == {**meta["runtime_preimage"], job["suite"]: oid((root / "visible" / job["suite"]).read_bytes())} and
               descriptor["visible"] == meta["visible"] and
               descriptor["archive"]["sha256"] == card["runtime"] and descriptor["suite"] == job["suite"],
               "pre-change test alignment")
        witness = item["witness"]
        demand(all(w["equal_raw"] for w in witness.values()), "witness differs from field")
        current = condensed((root / "hidden" / job["suite"]).read_text(encoding="utf-8"))
        vector, = job["vectors"]
        rule = job["rule"]
        counts.append(dict(step=step, prior=prior.get(rule), old=registered["count"], new=item["tests"],
                    delta=item["tests"]-registered["count"], same_vector=condensed(vector["code"]) in current,
                    vector=digest(vector), schema_parent=witness["parent"]["option_errors"],
                    schema_wrong=witness["wrong"]["option_errors"],
                    other_parent=witness["parent"]["failures"]-witness["parent"]["option_errors"],
                    other_wrong=witness["wrong"]["failures"]-witness["wrong"]["option_errors"]))
        prior[rule] = step
    counts_summary = {}
    for name, group in (("all", counts), ("sample", counts[::4])):
        counts_summary[name] = dict(steps=len(group), unique_vectors=len(set(n["vector"] for n in group)),
            repeated_rule=sum(n["prior"] is not None for n in group),
            tests_before=sum(n["old"] for n in group), tests_after=sum(n["new"] for n in group),
            new_smaller=sum(n["delta"] < 0 for n in group), same_size=sum(n["delta"] == 0 for n in group),
            similar_vector=sum(n["same_vector"] for n in group),
            schema_steps=sum(bool(n["schema_parent"] or n["schema_wrong"]) for n in group),
            schema_only_on_parent=sum(not n["other_parent"] for n in group),
            schema_only_on_wrong=sum(not n["other_wrong"] for n in group),
            schema_parent=sum(n["schema_parent"] for n in group),
            other_parent=sum(n["other_parent"] for n in group),
            schema_wrong=sum(n["schema_wrong"] for n in group),
            other_wrong=sum(n["other_wrong"] for n in group))
    put(HERE / "suites.jsonl", b"".join(encode(n)+b"\n" for n in counts))
    put(HERE / "static.json", encode(counts_summary)+b"\n")
    print(counts_summary)


if __name__ == "__main__":
    structural()
