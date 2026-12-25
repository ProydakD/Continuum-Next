"""Планирование и локальный эксперимент. Сеть не входит ни в один из этих путей."""

from collections import Counter
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from time import perf_counter

from .controllers import execute, plan, update_link, xor_result
from .protocol import Adviser, SKIP, canonical, digest, eligible, parse, prepare, require


@dataclass(frozen=True)
class Study:
    study: str
    split: str
    series: str
    repeat: int = 0


def _steps(config, row):
    visible = row["visible"]
    if config.study == "I":
        for i, current in enumerate(visible["steps"]):
            yield i, dict(history=visible["history"], current=current)
    else:
        yield 0, visible


def _measure(study, row, step, key):
    local = row["private"]
    if study == "I":
        return local["responses"][step][key]
    if study == "IV":
        return deepcopy(local["responses"][key])
    return local["outcomes"][row["visible"]["probes"][key]["id"]]


def native_path(config, row, journal):
    """Фиксация штатного плана раньше советника. Замыкание выдаёт только исполненную пробу."""
    history = []
    for i, visible in _steps(config, row):
        identity = row["project"], row["case"], i
        label = dict(asdict(config), project=identity[0], world=identity[1], step=i)
        pair = None if journal is None else journal[identity]
        frame = plan(config.study, visible, history, digest(label), i, pair)
        decision = execute(frame, visible, frame.native, lambda key: _measure(config.study, row, i, key))
        if config.study == "I":
            update_link(history, frame, visible, decision)
        yield label, visible, frame, decision


def requests(config, rows, journal, provider, counts):
    """Первое представление + зеркальное с теми же псевдонимами; никаких исходов в теле."""
    for row in rows:
        for label, _, frame, decision in native_path(config, row, journal):
            _, reason = eligible(frame.snapshot, frame.candidates)
            counts[reason or "eligible"] += 1
            if reason:
                continue
            for reverse in (False, True):
                ticket, _ = prepare(provider, frame.snapshot, frame.candidates, reverse)
                yield dict(label, provider=provider, model=ticket["body"]["model"],
                           branch="permutation" if reverse else "original",
                           native_sha256=digest(frame.native)), ticket


def _reference(frame, visible, private, step):
    """Только счётчик. Для II независимый критерий — непересечение образов двух классов XOR."""
    s = frame.snapshot
    if s.study == "I":
        useful = {k for k, value in enumerate(private["responses"][step]) if value == "fresh"}
    elif s.study == "IV":
        useful = {k for k, value in enumerate(private["responses"]) if value["status"] == "fresh"}
        if visible["signal"] is None:
            return SKIP, useful
    else:
        costs = {}
        for c in eligible(s, frame.candidates)[0]:
            images = [set(), set()]
            for bits in frame.possibilities:
                images[xor_result(bits, visible)].add(sum(bits[i] for i in c.fields))
            if images[0].isdisjoint(images[1]):
                costs[c.key] = c.cost
        winners = {k for k, price in costs.items() if price == min(costs.values())}
        return next(iter(winners)) if len(winners) == 1 else SKIP, set(costs)
    return next(iter(useful)) if len(useful) == 1 else SKIP, useful


def _proved(study, visible, result, private):
    if result["decision"] is None:
        return False
    if study == "I":
        return result["measurements"][-1]["observation"] == "fresh"
    if study == "II":
        answer = visible["goal"]["initial"]
        for part in visible["goal"]["order"]:
            answer ^= private["bits"][part]
        return answer == result["decision"]
    kits = min(n // k for n, k in zip(visible["stock"], visible["kit"], strict=True))
    return (result["decision"] == "confirm") == (kits - private["current"] >= visible["demand"])


def advice(frame, provider, lookup, reverse=False):
    """Преобразование псевдонима выполняется у контроллера и не входит в ответ провайдера."""
    record = Adviser(provider, lookup, reverse=reverse).advise(frame.snapshot, frame.candidates)
    if record["kind"] == "unavailable":
        return record, None, {}
    _, aliases = prepare(provider, frame.snapshot, frame.candidates, reverse)
    aliases[SKIP] = SKIP
    return record, aliases[record["selected"]], {aliases[k]: p for k, p in record["probabilities"].items()}


def sandbox_choice(before, current, record, selected, threshold):
    """Снимок перечитан; пересчитанный штатный выбор при любом расхождении имеет приоритет."""
    if before != current:
        return current.native, "state_changed"
    if record["kind"] != "proposal":
        return current.native, record["kind"]
    if threshold is None or record["confidence"] < threshold:
        return current.native, "low_confidence"
    pool, reason = eligible(current.snapshot, current.candidates)
    if reason or selected not in {c.key for c in pool}:
        return current.native, "inadmissible"
    return selected, "accepted"


def _ratio(n, d):
    return n / d if d else None


class Metrics:
    def __init__(self):
        self.counts = Counter()
        self.by_reason = Counter()
        self.bins = Counter()
        self.brier = []
        self.forecast = []
        self.cutoffs = Counter()
        self.gains = Counter()
        self.overhead = 0.0

    def observe(self, frame, record, selected, mirrored, probabilities, target, useful, accepted, actual):
        c = self.counts
        c["assigned"] += 1
        self.by_reason[record.get("reason", record["kind"])] += 1
        c[record["kind"]] += 1
        c["correct"] += selected == target
        c["useful"] += selected in useful
        c["planner_useful"] += frame.native in useful
        c["baseline_useful"] += frame.baseline in useful
        c["planner_correct"] += frame.native == target
        c["baseline_correct"] += frame.baseline == target
        c["constant_correct"] += eligible(frame.snapshot, frame.candidates)[0][0].key == target
        if mirrored is not None and selected is not None:
            c["order_pairs"] += 1
            c["order_changes"] += selected != mirrored
        if accepted:
            c["accepted"] += 1
            c["accepted_correct"] += selected == target
            c["planner_equal_coverage"] += frame.native == target
            c["baseline_equal_coverage"] += frame.baseline == target
        if record["kind"] == "proposal":
            confidence = record["confidence"]
            self.cutoffs[confidence] += 1
            self.gains[confidence] += int(selected == target) - int(frame.native == target)
        # Отсутствие квитанции — пропуск, не наблюдение о вреде модели.
        if selected is None:
            return
        c["valid"] += 1
        for name, old in (("planner", frame.native), ("baseline", frame.baseline)):
            category = ("both_right" if old == target else "fixed") if selected == target else (
                "spoiled" if old == target else "both_wrong")
            c[name + "_" + category] += 1
        if selected is not None and target != SKIP:
            self.brier.append(sum((p - (k == target)) ** 2 for k, p in probabilities.items()))
            p = probabilities[selected]
            bucket = min(9, int(p * 10))
            self.bins[bucket] += int(selected == target) - p
        # Прогноз аналогии засчитывается только против фактического свежего локального измерения.
        if record.get("analogy") is not None and actual is not None:
            self.forecast.append((record["analogy"] - int(actual)) ** 2)

    def report(self):
        c = self.counts
        return dict(counts=dict(c), reasons=dict(self.by_reason), advice_seconds=self.overhead,
                    correctness=_ratio(c["correct"], c["assigned"]) if c["valid"] else None,
                    conditional=_ratio(c["accepted_correct"], c["accepted"]),
                    abstention=_ratio(c["abstain"], c["assigned"]) if c["valid"] else None,
                    unavailable=_ratio(c["unavailable"], c["assigned"]),
                    order_changes=_ratio(c["order_changes"], c["order_pairs"]),
                    brier=_ratio(sum(self.brier), len(self.brier)), brier_n=len(self.brier),
                    ece=_ratio(sum(map(abs, self.bins.values())), len(self.brier)),
                    analogy_brier=_ratio(sum(self.forecast), len(self.forecast)), analogy_n=len(self.forecast))

    def select_threshold(self):
        require(self.cutoffs, "no_proposals_on_check")
        # Максимум исправленных минус испорченных при замещении только принятого совета.
        # Среди равных выигрышей выше покрытие. None означает не принимать ни одного.
        best, gain, n = (0, 0, None), 0, 0
        for threshold in sorted(self.cutoffs, reverse=True):
            gain += self.gains[threshold]
            n += self.cutoffs[threshold]
            if (gain, n) > best[:2]:
                best = (gain, n, threshold)
        return dict(gain=best[0], accepted=best[1], threshold=best[2])


def run(config, rows, *, journal=None, mode="off", provider=None, receipt=None,
        threshold=0, select_threshold=False, emit=None):
    """Один проход по выставленным мирам. sandbox никогда не пишет в штатную траекторию."""
    require(mode in ("off", "shadow", "replay", "sandbox"))
    require(not select_threshold or (config.split == "check" and mode == "replay"), "check_only")
    require(threshold is None or 0 <= threshold <= 1)
    metrics = Metrics()
    c = metrics.counts
    native_sha, sandbox_sha = sha256(), sha256()
    for row in rows:
        isolated = deepcopy(row) if mode == "sandbox" else None
        sandbox_history = []
        divergent = False
        for label, visible, frame, decision in native_path(config, row, journal):
            i = label["step"]
            frozen = canonical(decision)
            native_sha.update((frozen + "\n").encode())
            c["steps"] += 1
            c["native_cost"] += decision["cost"]
            c["native_proved"] += _proved(config.study, visible, decision, row["private"])
            c["native_extra"] += max(0, len(decision["measurements"]) - 1)
            _, reason = eligible(frame.snapshot, frame.candidates)
            c[reason or "eligible"] += 1
            if mode == "off":
                continue
            start = perf_counter()
            record, selected, probabilities = advice(frame, provider, receipt)
            _, mirrored, _ = advice(frame, provider, receipt, True)
            metrics.overhead += perf_counter() - start
            if not reason:
                target, useful = _reference(frame, visible, row["private"], i)
                compare = None
                if config.study in ("I", "IV") and decision["decision"] is not None:
                    measured = decision["measurements"][-1]["key"]
                    compare = frame.candidates[measured].fields[0] == 1
                accepted = (record["kind"] == "proposal" and threshold is not None
                            and record["confidence"] >= threshold)
                metrics.observe(frame, record, selected, mirrored, probabilities, target, useful, accepted, compare)
            if emit:
                emit(dict(label=label, native_sha256=digest(decision), advice=record))
            if mode == "sandbox":
                local = isolated["visible"]
                view = dict(history=local["history"], current=local["steps"][i]) if config.study == "I" else local
                fallback = None if divergent else (frame.native, frame.baseline)
                current = plan(config.study, view, sandbox_history, frame.snapshot.nonce, i)
                if fallback is not None and current.snapshot == frame.snapshot and current.candidates == frame.candidates:
                    # Одинаковый локальный префикс: фиксированный выбор настоящей ветви.
                    current = replace(current, native=fallback[0], baseline=fallback[1])
                first, why = sandbox_choice(frame, current, record, selected, threshold)
                result = execute(current, view, first, lambda k: _measure(config.study, isolated, i, k))
                c["sandbox_" + why] += 1
                c["sandbox_proved"] += _proved(config.study, view, result, isolated["private"])
                c["sandbox_cost"] += result["cost"]
                c["sandbox_extra"] += max(0, len(result["measurements"]) - 1)
                sandbox_sha.update((canonical(result) + "\n").encode())
                if config.study == "I":
                    update_link(sandbox_history, current, view, result)
                    divergent |= result["measurements"] != decision["measurements"]
            require(frozen == canonical(decision), "native_mutation")
    return dict(config=asdict(config), mode=mode, provider=provider, native_sha256=native_sha.hexdigest(),
                selected_threshold=metrics.select_threshold() if select_threshold else None, threshold=threshold,
                sandbox_sha256=sandbox_sha.hexdigest() if mode == "sandbox" else None, **metrics.report())


def read_worlds(path):
    with open(path, encoding="utf-8") as source:
        for line in source:
            yield parse(line)
