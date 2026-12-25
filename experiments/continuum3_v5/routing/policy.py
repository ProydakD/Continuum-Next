"""Детерминированные участники. Нет ID назначения, состояния соседей и эталона."""

from hashlib import sha256

BASELINES = ("INDEX", "LAST", "LOCAL", "OLD", "RULES", "TABLE")
CONTROLS = ("SQL", "PERMUTED", "DONOR", "EMPTY", "META", "MAP")
PARTICIPANTS = ("FULL", *BASELINES, *CONTROLS)
BRANCHES = {f"{p}:{budget}": (p, budget)
            for p in PARTICIPANTS for budget in (1, 2)}
BRANCHES["PAIR:2"] = ("PAIR", 2)


def _analogies(old, path, evidence):
    # Применять каждый переход, включая повторные обращения к той же группе.
    port, support = old, []
    for group, cue in path:
        for i, observation in enumerate(evidence):
            if (observation["group"], observation["cue"]) == (group, cue):
                port ^= observation["before"] ^ observation["after"]
                support.append(i)
                break
        else:
            return old, []
    return port, support


def _index(old, path, records):
    # Обратный индекс пар (группа, сигнал) -> битовая маска совпадений.
    # Чётность числа обменов важна только для нечётных повторений условия.
    postings, flips = {}, 0
    for i, row in enumerate(records):
        postings[row["group"], row["cue"]] = 1 << i
        if row["after"] != row["before"]:
            flips |= 1 << i
    active = 0
    for key in path:
        active ^= postings[key]
    return (old + (active & flips).bit_count()) % 2, [
        i for i in range(len(records)) if active >> i & 1]


def _table(old, path, records):
    transitions = {}
    for i, row in enumerate(records):
        group = row["group"], row["cue"]
        transitions[group, row["before"]] = row["after"], i
        transitions[group, 1-row["before"]] = 1-row["after"], i
    output, line_numbers = old, []
    for key in path:
        output, i = transitions[key, output]
        line_numbers.append(i)
    return output, line_numbers


def _rules(old, path, records):
    # Свести запрос от конца пути к условию на входе. Условия инвертируются
    # ровно на тех шагах, где последняя применимая запись меняет значение.
    wants_left, used = 0, []
    for group, cue in reversed(path):
        i = next(i for i in reversed(range(len(records)))
                 if records[i]["group"] == group and records[i]["cue"] == cue)
        r = records[i]
        wants_left = r["before"] if wants_left == r["after"] else 1-r["before"]
        used.append(i)
    return int(wants_left != old), used


def _donor(records):
    # Независимый синтетический источник с тем же алфавитом и формой обменов.
    copied = []
    for row in records:
        seed = ("donor-IV-v1:" + row["group"]).encode()
        bits = sha256(seed).digest()
        flip = bits[0] & 1
        before = (bits[1] >> row["cue"]) & 1
        copied.append(dict(row, before=before, after=before ^ row["cue"] ^ flip))
    return copied


def first(name, visible, role_map=None):
    """Только предъявленная информация; номера опор — с нуля в истории."""
    def chosen(port, rule, support=()):
        probe = None if port is None else visible["probes"][port]
        other = None if port is None else visible["probes"][1-port]
        return dict(first=probe, if_uninformative=other, rule=rule, support=list(support))

    if not visible["allowed"]:
        return chosen(None, "forbidden")
    old, records, signal = visible["old"], visible["history"], visible["signal"]
    if name == "PAIR":
        return chosen(0, "fixed_order")
    if name == "OLD" or signal is None:
        return chosen(old, "old" if name == "OLD" else "no_signal")
    if name in ("LOCAL", "META"):
        return chosen((old + sum(signal)) % 2, "cue_parity")
    if name == "LAST":
        i = max(i for i, r in enumerate(records) if r["group"] == visible["path"][-1])
        return chosen(records[i]["after"], "last_group", [i])
    path = list(zip(visible["path"], signal, strict=True))
    if name == "MAP":
        port = old
        for key in path:
            port = role_map[key][port]
        return chosen(port, "given_transition_map")
    method = {"INDEX": _index, "RULES": _rules, "TABLE": _table}.get(name, _analogies)
    port, support = method(old, path, records)
    reason = "missing_transition" if name == "EMPTY" else name.lower()
    return chosen(port, reason, support)


def plan(visible, full_history, sql_history):
    """Проекции контролей конструируются до передачи участникам."""
    plans = {}
    for name in (*PARTICIPANTS, "PAIR"):
        signal, records, roles = visible["signal"], visible["history"], None
        if name == "FULL":
            records = full_history
        elif name in ("SQL", "RULES"):
            records = sql_history
        elif name == "PERMUTED" and signal is not None:
            signal = [1-signal[0], *signal[1:]]
        elif name == "DONOR":
            records = _donor(records)
        elif name in ("EMPTY", "LOCAL"):
            records = []
        elif name == "META":
            records = [dict(group=r["group"], cue=r["cue"]) for r in records]
        elif name == "MAP":
            roles = {(r["group"], r["cue"]): ((0, 1) if r["before"] == r["after"] else (1, 0))
                     for r in records}
            records = []
        view = dict(visible, history=records, signal=signal)
        plans[name] = first(name, view, roles)
    return plans


def propose(visible, response):
    """Предложение после реально открытого локального ответа, не исполнение."""
    if not visible["allowed"] or response["status"] != "fresh":
        return None
    enough = all(stock >= unit * (visible["demand"] + response["reserve"])
                 for stock, unit in zip(visible["stock"], visible["kit"], strict=True))
    return dict(action="confirm" if enough else "reject", basis=response["receipt"])
