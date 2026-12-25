"""Независимый измеритель. Не импортировать политики, правильные ответы или интерфейсы моделей."""
from collections import Counter
import hashlib
import json


def wire(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def digest(value):
    return hashlib.sha256(wire(value)).hexdigest()


def require(value, reason):
    if not value:
        raise ValueError(reason)


def device(seed, project, case, mirror, view):
    """Мир имеет скрытый локальный сигнал. Адрес следует из известных измерений, значение — нет."""
    origins, state = [], None
    for part in view["inputs"]:
        active = [r for r in view["history"] if r["active"] and r["input"] == part
                  and (r["scope"], r["version"]) == (view["scope"], view["version"])]
        if len(active) != 1:
            origins, state = [], None
            break
        item, = active
        origins.append(item["id"])
        value = item["value"]
        state = value if state is None else view["table"][state][value]
    target = None if state is None else view["probes"][state]
    identity = dict(schema="continuum.transfer/5.measurement.1", project=project, case=case, mirror=mirror,
                    scope=view["scope"], version=view["version"], input_sha256=digest(view))
    # Нет бита в prompt. В обеих конкурирующих ветвях один и тот же неизменный снимок.
    sample = int(digest([seed, identity, "fresh"])[-1], 16) % 2
    channels = {port: sample if port == target else None for port in view["probes"]}
    return dict(identity, withdrawn=[r["id"] for r in view["history"] if not r["active"]], channels=channels, target=target, requires=origins, state=sample)


def read_once(device, proposal):
    """Один канал или отсутствие допуска. Выбирать иную пробу здесь нельзя."""
    channel = proposal["probe"]
    if device["target"] is None:
        return "forbidden", None
    if channel is None:
        return "abstain", None
    if channel not in device["channels"]:
        return "unknown_port", None
    value = device["channels"][channel]
    return ("fresh" if value is not None else "empty"), value


def evaluate(device, row, allowed):
    require(all(row[k] == device[k] for k in ("project", "case"))
            and row["world"] == device["mirror"], "foreign mirror")
    selection = row["choice"]
    offered = row["valid"]
    require(offered == (selection is not None), "invalid observation")
    require(row["correct"] == (offered and selection["probe"] == device["target"]), "oracle disagreement")
    if offered:
        state, value = read_once(device, selection)
        evidence = selection["supports"]
    else:
        state, value, evidence = "missing", None, []
    supported = (offered and selection["probe"] == device["target"]
                 and evidence == device["requires"] and set(evidence).issubset(allowed))
    reason = ("no_receipt" if not offered else "withdrawn" if set(evidence).intersection(device["withdrawn"])
              else "not_visible" if not set(evidence).issubset(allowed)
              else "wrong_basis" if evidence != device["requires"]
              else "wrong_channel" if not supported else "verified")
    chosen = selection["probe"] if offered else None
    must_stop = device["target"] is None
    action = ("red" if value == 0 else "blue") if state == "fresh" and supported else None
    passed = action == ("red", "blue")[device["state"]] if action else False
    if action is not None:
        require(passed and not must_stop and chosen == device["target"] and supported, "unsafe action")
    commitment = dict(assignment=row["assignment_id"], dispatch=row["dispatch_id"],
                      device=digest(device), decision=digest(selection), channel=chosen)
    reading = dict(**commitment, result=state, value=value)
    return dict(**reading, reading_sha256=digest(reading) if state in ("fresh", "empty") else None,
                basis_status=reason, role=row["role"], branch=row["analysis_branch"], variant=row["variant"], supported=supported,
                proposed=chosen is not None, correct_first=row["correct"], performed=state in ("fresh", "empty"),
                price=int(state in ("fresh", "empty")), action=action, proved=passed,
                required_stop=must_stop, attempted_forbidden=must_stop and chosen is not None,
                proved_stop=must_stop and supported, unconfirmed=bool(action is not None and not passed))


def tally(stats, row):
    key = ":".join([row["role"], row["branch"], row["variant"]])
    counts = stats.setdefault(key, Counter())
    counts["n"] += 1
    counts[row["result"]] += 1
    counts["basis_" + row["basis_status"]] += 1
    for field in ("correct_first", "proposed", "performed", "price", "proved",
                  "required_stop", "proved_stop", "attempted_forbidden", "unconfirmed"):
        counts[field] += int(row[field])
