"""Повтор раскрытого примера Transfer4 на старом снимке, не тест новой версии."""

from collections import Counter

from .ledger import digest, encode, require, write


def reproduce(out):
    from experiments.continuum3_v4 import design, synthesis as s, worlds

    core = design.core_identity()
    out.mkdir(parents=True)
    total = Counter()
    with (out / "old.jsonl").open("xb") as stream:
        for index in range(128):
            public, private = worlds.generate("I", "open", design.SEEDS["open"], index)
            witnesses = s.audit_i(public, private)["witnesses"]
            queries = {k: private[k] for k in ("repeat", "tests", "composition")}
            variants = dict(s._variants(public, private, witnesses))
            variants["clean"] = public["episodes"]
            for name in ("clean", "false", "conflict"):
                facts = variants[name]
                decision = s.infer_i(s.spec_for(public), facts)
                answer = s.answer_i(decision, **queries)
                control = s._controller(public, facts, decision, answer, queries)
                verdict = s.judge_i(public, private, decision, answer, records=facts)
                error = control["accepted"] and not verdict["solved"]
                total[name + "_accepted"] += int(control["accepted"])
                total[name + "_error"] += int(error)
                stream.write(encode(dict(index=index, project=public["project"], name=name,
                                         facts_sha256=digest(facts), decision=decision, control=control,
                                         answer=answer, verdict=verdict, error=error)) + b"\n")
    require(total["false_error"] == total["clean_accepted"] == 128, "historical divergence")
    require(total["clean_error"] == total["conflict_accepted"] == 0, "historical divergence")
    result = dict(total, n=128, seed=design.SEEDS["open"], phase="open", version="2.7.1",
                  core_manifest_sha256=core)
    write(out / "summary.json", result)
    return result
