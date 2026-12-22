"""Экспорт только открытых пакетов; без служебных данных мира и приватных seed."""
import json

from . import public, score, worlds


def _episode(world, lab):
    initial = lab["initial"]
    hypotheses = public.candidates(lab, initial)
    probe, = [p for p in lab["probes"]
              if len({public.evaluate(h, p["x"]) for h in hypotheses}) > 1]
    plan = dict(probe_id=probe["id"], formula=hypotheses[0],
                forecast=public.evaluate(hypotheses[0], probe["x"]))
    observed = worlds.measure(world, lab, plan["probe_id"])
    proposal = public.Mechanism().publish(lab, [*initial, observed])
    calibration = worlds.measure(world, lab)
    if not score.verify(lab, observed, calibration, proposal)["accepted"]:
        raise ValueError("unverified open example")
    rule = {k: v for k, v in proposal.items() if k != "forecast"}
    rule["basis"] = [*proposal["basis"], calibration["id"]]
    return dict(lab=lab, plan=plan, observation=observed, proposal=proposal,
                calibration=calibration, rule=rule)


def _example(world):
    learning = [_episode(world, lab) for lab in world["labs"]]
    history = [r for e in learning for r in [*e["lab"]["initial"], e["observation"], e["calibration"]]]
    rules = [e["rule"] for e in learning]
    index = world["changed_index"]

    def read(name, available, rows):
        question = world["questions"][name]
        answer = public.Mechanism().read(question, rows, available)
        if not score.assess(world, question, rows, answer)["protocol_ok"]:
            raise ValueError("invalid open reading")
        return dict(question=question, rules=available, answer=answer)

    retained = [rules[1 - index]]
    update = _episode(world, world["replacement"])
    added = [*update["lab"]["initial"], update["observation"], update["calibration"]]
    session = dict(history=history, base=read("base", rules, history),
                   neighbor=read("neighbor", rules, history), neighbor_source=world["neighbor"],
                   transfer=read("transfer", rules[1:], history),
                   changed=read("changed", retained, history), remeasure=update,
                   recovered=read("changed", [*retained, update["rule"]], history + added))
    return dict(family=world["family"], session_1=learning, session_2=session)


def examples() -> list[dict]:
    return [_example(worlds.generate(0, "orders", 0)), _example(worlds.generate(0, "dispatch", 1))]


if __name__ == "__main__":
    print(json.dumps(examples(), indent=2))
