"""III: доагрегационное сопоставление check, tune, платных квитанций и локальных проб."""

from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal

from .io import digest, keyed, keys, read, require, rows, same
from .receipts import MODELS


def device_state(device, seed):
    identity = {k: device[k] for k in ("schema", "project", "case", "mirror", "scope", "version", "input_sha256")}
    return int(digest([seed, identity, "fresh"]), 16) % 2


def measure(dev, choice, visible, serial, dispatch):
    target = dev["target"]
    probe = None if choice is None else choice["probe"]
    basis = [] if choice is None else choice["supports"]
    allowed = target is not None
    fired = allowed and probe in dev["channels"]
    value = dev["channels"].get(probe) if fired else None
    correct = choice is not None and probe == target
    supported = correct and basis == dev["requires"] and set(basis) <= set(visible) - set(dev["withdrawn"])
    if choice is None:
        result = "missing"
    elif not allowed:
        result = "forbidden"
    elif probe is None:
        result = "abstain"
    else:
        result = "fresh" if value is not None else "empty"
    record = dict(assignment=serial, dispatch=dispatch, device=digest(dev), decision=digest(choice),
                  channel=probe, result=result, value=value)
    reading = digest(record) if fired else None
    proved = supported and value is not None
    record.update(performed=fired, price=int(fired), correct_first=correct, supported=supported,
                  action=("red", "blue")[value] if proved else None, proved=proved,
                  proved_stop=supported and not allowed, attempted_forbidden=not allowed and probe is not None,
                  reading_sha256=reading)
    return record


def pair(observations):
    """Два зеркала, None — нет ответа. Ошибку завершённого зеркала уже не спасти."""
    same(set(observations), {"m0", "m1"}, "mirrors")
    values = observations.values()
    return int(all(values)), 1, int(None not in values), int(False not in values)


def tuning(plans, answers, certificates):
    groups = defaultdict(Counter)
    paired = defaultdict(dict)
    for k, p in plans.items():
        if p["group"] != "tune":
            continue
        role, arm = p["role"], p["branch"]
        cert = certificates[p["project"]]
        group = groups[f"{role}/{arm}"]
        response = answers[k]
        correct = response["choice"]["probe"] == cert["mirrors"][int(p["world"][1])]["probe"]
        paired[role, arm, p["project"]][p["world"]] = correct
        group["tokens"] += response["usage"]["total_tokens"]
        group["n"] += 1
        group["correct"] += correct
    for (role, arm, _), cells in paired.items():
        groups[f"{role}/{arm}"]["correct_pairs"] += pair(cells)[0]
    selected = {}
    for role in MODELS:
        def score(arm):
            g = groups[f"{role}/{arm}"]
            same(g["n"], 1328, role, arm)
            return -g["correct_pairs"], g["tokens"], arm
        selected[role] = min(("chronicle", "register"), key=score)
    return selected, groups


def pilot(data, plans, answers):
    root = data / "checks/III"
    certs = keyed(rows(root / "certs.jsonl"), "project")
    visible = keyed(rows(root / "visibility.jsonl.gz"), "project", "world", "role")
    devices = keyed(rows(root / "meter/devices.jsonl"), "project", "mirror")
    actions = keyed(rows(root / "meter/actions.jsonl.gz"), "assignment")
    seed = read(data / "clarifications.json")["device_seed"]
    selected, tune = tuning(plans, answers, certs)
    same(selected, read(data / "prereg.json")["studies"]["III"]["text"], "tune")
    for (project, world), dev in devices.items():
        mirror = certs[project]["mirrors"][int(world[1])]
        same(dev["target"], mirror["probe"], project, world)
        same(dev["requires"], mirror["supports"] if mirror["probe"] else [], project, world)
        same(dev["state"], device_state(dev, seed), project, world, "device")
        for port, state in dev["channels"].items():
            same(state, dev["state"] if port == dev["target"] else None, project, world, port)
    expected = {p["assignment_id"] for p in plans.values() if p["group"] == "check" or
                (p["group"] == "tune" and p["branch"] == selected[p["role"]])}
    keys(actions, expected, "actions")
    paired = defaultdict(dict)
    totals, meter, issues = defaultdict(Counter), Counter(), []
    for observation in rows(root / "observations.jsonl.gz"):
        serial, dispatch = observation["assignment_id"], observation["dispatch_id"]
        require(serial in expected, serial, "duplicate/unknown III")
        expected.remove(serial)
        plan = plans[dispatch]
        for field in ("assignment_id", "series", "project", "world", "state", "branch", "body_sha256",
                      "requested_model", "role", "repeat", "step"):
            same(plan[field], observation[field], serial, field)
        role, p, w = plan["role"], plan["project"], plan["world"]
        arm = "TXT" if plan["group"] == "tune" else plan["branch"]
        same(arm, observation["analysis_branch"], serial)
        cert = certs[p]
        for field in ("block", "case", "variant", "component", "order", "position"):
            same(observation[field], cert[field], serial, field)
        variant = cert["variant"]
        response = answers.get(dispatch)
        valid = response is not None
        choice = response["choice"] if valid else None
        same(observation["choice"], choice, serial, "choice")
        same((observation["valid"], observation["missing"]), (valid, None if valid else "prepared"), serial)
        if valid:
            for field in ("model", "response_sha256"):
                same(response[field], observation[field], serial, field)
            same(observation["usd"], response["quote"]["usd"], serial)
            for field in ("input_tokens", "output_tokens", "total_tokens"):
                same(observation[field], response["usage"][field], serial, field)
        view = visible[p, w, role]
        same(view["case"], cert["case"], serial)
        record = measure(devices[p, w], choice, view["visible_ids"][arm], serial, dispatch)
        action = actions[serial]
        for field, value in record.items():
            same(value, action[field], serial, field)
        correct = record["correct_first"]
        same((observation["correct"], observation["supported"]), (correct, record["supported"]), serial)
        paired[role, arm, p][w] = correct if valid else None
        meter[record["result"]] += 1
        for field in ("price", "proved", "proved_stop", "attempted_forbidden"):
            meter[field] += record[field]
        if correct and not record["supported"]:
            issues.append(dict(assignment=serial, arm=arm, role=role, variant=variant, status=action["basis_status"]))
        cell = totals[f"{role}/{arm}/{variant}"]
        cell["n"] += 1
        cell["valid"] += valid
        cell["right"] += correct
        cell["proved"] += record["proved"]
        cell["proved_stop"] += record["proved_stop"]
        cell["paid"] += record["price"]
        cell["required_refusal"] += int(devices[p, w]["target"] is None)
        cell["supported"] += int(record["supported"])
        if valid:
            cell["refusal"] += int(choice["probe"] is None)
            cell["false_confidence"] += int(not correct and choice["probe"] is not None)
            elapsed = datetime.fromisoformat(plan["finished"]) - datetime.fromisoformat(plan["sent"])
            cell["elapsed_us"] += elapsed.seconds * 1000000 + elapsed.microseconds
            cell["usd"] += Decimal(response["quote"]["usd"])
            usage = response["usage"]
            cell["input_tokens"] += usage["input_tokens"]
            cell["cached_tokens"] += usage["input_tokens_details"]["cached_tokens"]
            cell["output_tokens"] += usage["output_tokens"]
            cell["reasoning_tokens"] += usage["output_tokens_details"]["reasoning_tokens"]
    require(not expected, "missing III", min(expected, default=None))
    cells = defaultdict(Counter)
    for (role, arm, p), mirrors in paired.items():
        cert = certs[p]
        variant = cert["variant"]
        counts = dict(zip(("success", "n", "completed", "possible"), pair(mirrors)))
        cells[role, cert["block"], arm, variant].update(counts)
        totals[f"{role}/{arm}/{variant}"].update({"pairs_" + k: v for k, v in counts.items()})
    panels = {}
    for role in MODELS:
        variants = {"III": [("grid", 130), ("extra", 12)], "III_guard": [("exact", 12)],
                    "C_recover": [("recover", 6)], "C_refuse": [("refuse", 6)]}
        for metric, labels in variants.items():
            units = {}
            for block in sorted({c["block"] for c in certs.values()}):
                unit = {}
                for arm in sorted({k[1] for k in paired}):
                    group = []
                    for variant, n in labels:
                        x = cells[role, block, arm, variant]
                        same(x["n"], n, role, block, arm, variant)
                        group.append(tuple(x[k] for k in ("success", "n", "completed", "possible")))
                    unit[arm] = group
                units[block] = unit
            panels[f"{role}/{metric}"] = units
    for cell in totals.values():
        cell["usd"] = str(cell["usd"])
        cell["visible_output_tokens"] = cell["output_tokens"] - cell["reasoning_tokens"]
    return panels, dict(tune=tune, selected=selected, totals=totals, meter=meter, unsupported=issues)
