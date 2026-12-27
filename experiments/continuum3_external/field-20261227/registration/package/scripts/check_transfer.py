"""python -B scripts/check_transfer.py REPO — пересчёт по сохранённым ответам и эталонам.
Только чтение. Не запускает Store, recommend или модель. Python 3.11+, stdlib.
"""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

REVISION = "c853099725d0c320210fe4efa4dac33869977eb6"
DIGESTS = {
    "tide/124": "81040959aae5fc5b1a51c1b446fcd4cb6b8b3cff5af7b435c3fced43d27ac1d2",
    "mirage/097": "94b5ea31e9ef3487c6214dad978c07099fed06d1b6e72ec65b4f1e91f3e5d479",
}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def inputs(root, experiment, keys):
    directory = root / "experiments" / experiment
    names = ["responses.json", "result.json", *(k + ".txt" for k in keys)]
    files = {name: (directory / name).read_text("utf-8") for name in sorted(names)}
    # Фиксируем также текст карточек и ошибочные ответы с тем же общим баллом.
    data = "".join(name + "\0" + text + "\0" for name, text in files.items())
    check(sha256(data.encode()).hexdigest() == DIGESTS[experiment], experiment + ": snapshot mismatch")
    return ({k: files[k + ".txt"].splitlines() for k in keys},
            json.loads(files["responses.json"]), json.loads(files["result.json"]))


def tide(root):
    pairs = ("404", "405", "406", "407")
    cards, answers, saved = inputs(root, "tide/124", [g + p for g in "xy" for p in pairs])
    truth = saved["actual"]
    scores = {}
    counts = {g: Counter() for g in "xy"}
    for p in pairs:
        x, y = cards["x" + p], cards["y" + p]
        codes = x[-32:]
        check((x == y) == (p == "404") and codes == y[-32:] and set(codes) == set(truth), p)
        for g in "xy":
            name = g + p
            misses = [c for c, a in zip(codes, answers[name], strict=True) if int(a) != truth[c]]
            counts[g].update(misses)
            scores[name] = dict(errors=len(misses), false_use=sum(1 - truth[c] for c in misses), cases=misses)

    def totals(omit=None):
        keep = [p for p in pairs if p != omit]
        out = {g: {m: sum(scores[g + p][m] for p in keep) for m in ("errors", "false_use")} for g in "xy"}
        out["constant_errors"] = len(keep) * min(Counter(truth.values()).values())
        return out

    check(scores == saved["scores"] and totals() == saved["totals"], "tide/124: score mismatch")
    return dict(distinct_cases=len(truth), identical_pair="404", full=totals(),
                omit_pair={p: totals(p) for p in pairs}, errors_by_case=counts)


def mirage(root):
    people = "pqr"
    cards, answers, saved = inputs(root, "mirage/097", people)
    reference = saved["reference"]
    # Исходные номера 1..16 определяются по полному тексту строк карточки p.
    ids = range(1, 17)
    questions = {line.split(". ", 1)[1]: j for j, line in enumerate(cards["p"][-16:], 1)}
    errors, asks, orders = {}, {}, {}
    for who in people:
        order = [questions[line.split(". ", 1)[1]] for line in cards[who][-16:]]
        check(sorted(order) == list(ids), who)
        orders[who] = order
        answer, picks = answers[who].split()
        errors[who] = {j for j, a in zip(order, answer, strict=True) if a != reference[j - 1]}
        asks[who] = {order[int(i) - 1] for i in picks.split(",")}

    details = {}
    diagnostics = Counter()
    for who, wrong in errors.items():
        others = [p for p in people if p != who]
        freq = Counter(j for p in others for j in errors[p])
        outside = Counter(j for p in others for j in errors[p] - asks[p])
        rank = sorted(ids, key=lambda j: (-freq[j], -outside[j], j))
        mail = set(rank[:4])
        scores = dict(mail=len(mail & wrong), requested=len(asks[who] & wrong),
                      first=len(set(range(1, 5)) & wrong), uniform=len(wrong) * 4 / 16)
        details[who] = dict(errors=sorted(wrong), ask=sorted(asks[who]), mail=sorted(mail), scores=scores)
        # Два дополнительных сравнения вне исходного плана.
        by_count = sorted(ids, key=lambda j: (-freq[j], j))
        diagnostics["frequency_then_id"] += len(set(by_count[:4]) & wrong)
        diagnostics["first_four_as_presented"] += len(set(orders[who][:4]) & wrong)

    # Исключаем только получателя из суммы. Состав доноров и адреса не меняем.
    def totals(omit=None):
        keep = [p for p in people if p != omit]
        hits = {m: sum(details[p]["scores"][m] for p in keep) for m in saved["total"]}
        return dict(checks=4 * len(keep), errors=sum(len(errors[p]) for p in keep), hits=hits)

    check(details == saved["details"] and totals()["hits"] == saved["total"], "mirage/097: score mismatch")
    return dict(distinct_cases=len(ids), full=totals(), post_hoc_hits=diagnostics,
                omit_recipient_fixed_mail={p: totals(p) for p in people},
                errors_by_case=Counter(j for row in errors.values() for j in row),
                mail_hits_by_case=Counter(j for p in people for j in details[p]["mail"] if j in errors[p]))


def main():
    try:
        check(len(sys.argv) == 2, "python -B scripts/check_transfer.py REPO")
        root = Path(sys.argv[1])
        result = dict(snapshot=REVISION, tide_124=tide(root), mirage_097=mirage(root))
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        print(json.dumps({"error": str(exc)}))
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
