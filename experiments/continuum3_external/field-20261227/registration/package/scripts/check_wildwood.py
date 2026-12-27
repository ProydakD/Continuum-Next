"""Python 3.11+. python -B scripts/check_wildwood.py REPO. Код из REPO не исполняется."""
import ast
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

REV = "c853099725d0c320210fe4efa4dac33869977eb6"
NAMES = ("022/run.py 033/run.py 049/run.py 064/run.py 099/result.json 100/result.json "
         "100/responses.json 100/a.txt 100/b.txt 100/witness.py 100/run.py 099/stage.py").split()
SHA = "22db000924b8201335d7c23125f7630ccd988e766b37892c1b327ed02b944f20"


def check(ok, label):
    if not ok:
        raise ValueError(label)


def constant(source, name):
    return next(ast.literal_eval(s.value) for s in ast.parse(source).body
                if isinstance(s, ast.Assign) and getattr(s.targets[0], "id", None) == name)


def copy_test():
    # Независимый аналог трёх перехватчиков Book из 100/witness.py.
    seen = set()

    class Page(dict):
        def __getitem__(self, k):
            seen.add(k)
            return super().__getitem__(k)

        def get(self, k, default=None):
            seen.add(k)
            return super().get(k, default)

        def __contains__(self, k):
            seen.add(k)
            return super().__contains__(k)

    page = Page(recommended="a", ranked=[1])
    _ = page["recommended"], page.get("ranked"), "absent" in page
    check(seen == {"recommended", "ranked", "absent"}, "Перехватчики")
    seen.clear()
    changed = json.dumps(page.copy()) != json.dumps({"ranked": [1]})
    return {"changed": changed, "keys_read": sorted(seen)}


def verify(root):
    data = {n: (root / "experiments/wildwood" / n).read_text("utf-8") for n in NAMES}
    # UTF-8 с переводами строк LF. Проверяем содержимое входов, включая распакованный ZIP.
    digest = hashlib.sha256(b"".join(n.encode() + b"\0" + s.encode() + b"\0"
                                     for n, s in data.items())).hexdigest()
    check(digest == SHA, f"Входы отличаются от {REV}. SHA-256 = {digest}")
    traces = json.loads(data["099/result.json"])["checks"]["scoped"]
    clients = sorted(int(k) for k, v in traces.items() if "planning.recommend" in v)
    check(len(traces) == 12 and tuple(clients) == constant(data["100/run.py"], "CLIENTS"),
          "Выбор клиентов из 099")
    fields = constant(data["100/witness.py"], "FIELDS")
    saved = json.loads(data["100/result.json"])
    ref = saved["checks"]
    rows = ref["runs"]
    check(set(rows) == set(map(str, clients)), "Набор клиентов в 100")
    pairs = [(str(i), f) for i in clients for f in fields]
    check(all(set(row["outcomes"]) == set(fields) for row in rows.values()), "Поля")
    outcomes = [rows[i]["outcomes"][f] for i, f in pairs]
    truth = "".join("0" if x == "same" else "1" for x in outcomes)
    check(truth == saved["truth"] and saved["n"] == len(pairs) == 32
          and truth.count("1") == 9, "Исходы")
    masks = {"call": "1" * len(pairs),
             "receipt": "".join(str(int(f in rows[i]["read"])) for i, f in pairs),
             "literal": "".join(str(int(any(q + f + q in data[f"{int(i):03}/run.py"]
                                             for q in "'\""))) for i, f in pairs)}
    answers = json.loads(data["100/responses.json"])
    costs, missed = {}, {}
    for name, mask in (masks | answers).items():
        diff = [j for j, (a, b) in enumerate(zip(mask, truth, strict=True)) if a != b]
        missed[name] = ["/".join(pairs[j]) for j in diff if truth[j] == "1"]
        fn = len(missed[name])
        costs[name] = {"reruns": mask.count("1"), "miss": fn, "extra": len(diff) - fn}
        if name in masks:
            check(costs[name] == ref["costs"][name], name)
            if name != "call":
                check(mask == ref[name], name + " mask")
        else:
            score = {"first": mask, "correct": len(pairs) - len(diff), "length_ok": True,
                     "miss": [j + 1 for j in diff], "false_no": fn, "false_yes": len(diff) - fn,
                     "bytes": len(data[f"100/{name}.txt"].encode())}
            check(score == saved["scores"][name], "Карточка " + name)
    control = copy_test()
    check(control == ref["silent_copy"] == {"changed": True, "keys_read": []}, "Копия")
    return {"ok": True, "revision": REV, "inputs_sha256": digest,
            "scope": "Пересчёт по сохранённым scoped, read, outcomes и responses. "
                     "Литералы взяты из файлов клиентов в указанной ревизии. "
                     "Отдельно воспроизведено копирование с аналогом Book. "
                     "Клиенты из fae365f и сессии модели заново не запускались.",
            "traces_099": len(traces), "clients": clients, "fields": fields, "pairs": len(pairs),
            "changed": truth.count("1"), "outcomes": Counter(outcomes), "costs": costs,
            "missed_pairs": missed, "silent_copy_outside_32": control}


if __name__ == "__main__":
    try:
        if len(sys.argv) != 2:
            raise ValueError("python -B scripts/check_wildwood.py REPO")
        report = verify(Path(sys.argv[1]))
    except (OSError, ValueError, KeyError, TypeError, SyntaxError, StopIteration) as error:
        report = {"ok": False, "error": str(error) or type(error).__name__}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0 if report["ok"] else 1)
