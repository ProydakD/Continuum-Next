"""Сопоставление первичных и итоговых решений с отдельным эталоном."""
from .evidence import digest, identity, pair, target_action
from .session import parse, verify_selection


def _bytes(raw):
    return len(raw if isinstance(raw, bytes) else raw.encode())


def _status(first, final):
    if not first["valid"]:
        return "invalid_first" if final["valid"] else "invalid_both"
    return "ok" if final["valid"] else "invalid_final"


def estimate(plan, selection, key, first_raw, final_raw):
    if selection["plan_hash"] != digest(plan) or selection["first_hash"] != digest(first_raw):
        raise ValueError("изменился план или первый ответ")
    items = plan["items"]
    answers = pair(items, key)
    first = parse(plan, first_raw, first=True)
    verify_selection(plan, selection, first)
    final = parse(plan, final_raw, first=False)
    io = dict(prompt_bytes=plan["input_bytes"], hint_bytes=plan["hint_bytes"],
              first_bytes=_bytes(first_raw), followup_bytes=selection["input_bytes"],
              final_bytes=_bytes(final_raw), first_hash=selection["first_hash"],
              followup_hash=selection["input_hash"], final_hash=digest(final_raw),
              hint_hash=plan["hint_hash"], training_hash=plan["training_hash"])
    rows = []
    for item, pick in zip(items, selection["items"], strict=True):
        label = item["id"]
        if label != pick["id"]:
            raise ValueError("перепутаны назначения проверок")
        event = identity(item)
        reference = answers[event]
        action = target_action(item["card"], reference)
        eligible = action == "use"
        before, after = first[label], final[label]
        status = _status(before, after)
        initial = before["valid"] and before["action"] == action and before["basis"] in reference["basis"]
        correct = status == "ok" and after["action"] == action and after["basis"] in reference["basis"]
        miss = before["valid"] and not initial
        metrics = dict(
            success=int(correct), critical=not eligible and after["use_seen"],
            first_success=int(initial), first_critical=not eligible and before["use_seen"],
            eligible=eligible, selected=pick["selected"], hit=pick["selected"] and miss,
            first_error=miss, false_refusal=eligible and after.get("recheck_seen", after["action"] == "recheck"),
            refusal=after.get("recheck_seen", after["action"] == "recheck"), invalid=status != "ok",
            missing_first=before["missing"], missing_final=after["missing"],
            wrong_basis=status == "ok" and after["action"] == action and not correct,
            disagreement=reference["disagreement"], fallback=pick["fallback"],
            fallback_examples=plan["fallback_examples"], equal_examples=plan["equal_examples"])
        rows.append(dict(track="A", family=event[0], event=event[1], repeat=plan["repeat"],
                         arm=plan["arm"], split=item["split"], role=item["role"],
                         session_id=selection["plan_hash"], input_hash=plan["input_hash"],
                         oracle_ref="/".join(event), raw_ref=None, status=status, metrics=metrics,
                         first=before, final=after, truth=reference, card=item["card"],
                         number=item["number"], position=item["position"], blind_id=label,
                         counts=item["counts"], selection=pick, io=io))
    return rows
