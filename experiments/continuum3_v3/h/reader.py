"""Проекции H и исполнитель. Здесь нет seed, ответов прибора, калибровок и графа истин."""
from dataclasses import dataclass
import json

from .. import public
from ..codec import digest, require, wire
from ..e import evaluate


@dataclass(frozen=True)
class Mode:
    view: str
    policy: str
    execute: bool = False


NONE = Mode("none", "strong")
RAW = Mode("raw", "strong")
NOTE = Mode("note", "relevant")
STATIC = Mode("rules", "relevant")
EXEC = Mode("rules", "relevant", True)
PLAN = Mode("rules", "plugin", True)
WINDOWS = {"H0": range(0), "H4": range(20, 24), "H12": range(12, 24),
           "H24": range(24), "first12": range(12), "irrelevant": range(24)}
SHARED = {**{k: Mode("raw", "relevant") for k in WINDOWS}, "ideal": Mode("ideal", "relevant"),
          "H24_raw": RAW, "H24_note": NOTE, "H24_static": STATIC, "H24_exec": EXEC,
          "H24_plan": PLAN, "H0_plan": Mode("none", "plugin", True)}
OWN = dict(none=NONE, raw=RAW, note=NOTE, static=STATIC, exec=EXEC, plan=PLAN,
           no_history=Mode("none", "plugin", True), no_exec=Mode("rules", "plugin"),
           no_choice=Mode("rules", "choice_off", True), all_off=Mode("none", "off"))
SCOPE = ("project", "source", "version", "environment")


def snapshot(name):
    if name in WINDOWS:
        return name
    return "H0" if name == "H0_plan" else "H24"


def size(item):
    return len(wire(item).encode())


def _note(pairs):
    compact = [[[h["scope"][k] for k in SCOPE], *[[r["id"], r["x"], r["y"]] for r in h["rows"]]]
               for h in pairs]
    restored = [dict(scope=dict(zip(SCOPE, keys, strict=True)),
                     rows=[dict(id=k, x=x, y=y) for k, x, y in readings])
                for keys, *readings in json.loads(wire(compact))]
    require(wire(restored) == wire(pairs), "lossy H note")
    return compact, restored


def _compatible_shape(pair, p):
    # У oracle вход всех пар должен иметь тип текущего семейства.
    return pair["rows"][0]["x"].keys() == p["initial"]["x"].keys()


def field(p, pair):
    axes = {h["field"] for h in public.candidates(p, pair["rows"])}
    require(len(axes) == 1, "not a selector proof")
    return axes.pop()


def project_view(mode, pairs, p):
    """Доступен только оплаченный журнал. Даже идеальный поиск не знает правильного поля."""
    if mode.view == "none":
        require(not pairs, "unexpected access to the ledger")
    rendered = pairs
    if mode.view == "note":
        rendered, pairs = _note(pairs)
    history = [h for h in pairs if _compatible_shape(h, p)]
    compiled = len(history) if mode.view == "rules" else 0
    source = p["scope"]["source"]
    rules = []
    if mode.view == "rules":
        for pair in history:
            rules.append(dict(scope=pair["scope"], field=field(p, pair),
                              basis=[r["id"] for r in pair["rows"]]))
        rendered = rules
        # Отбор через сами правила: сохраняем противоречия и устаревшие основания.
        index = {r["id"]: pair for pair in history for r in pair["rows"]}
        rules = [r for r in rules if r["scope"]["source"] == source]
        history = [index[r["basis"][0]] for r in rules]
        axes = {r["field"] for r in rules} if all(r["scope"] == p["scope"] for r in rules) else set()
        if rules:
            require(public.support(p, history)[0] == (axes if len(axes) == 1 else set()),
                    "compiled scope mismatch")
    elif mode.view == "ideal":
        history = [h for h in history if h["scope"]["source"] == source]
        rendered = history
    require([h for h in history if h["scope"]["source"] == source] ==
            [h for h in pairs if h["scope"]["source"] == source], "scope suppressed")
    return history, dict(view=mode.view, scanned=len(pairs), compiled=compiled, bytes=size(rendered),
                         sha256=digest(rendered), rules=rules, visible=digest(history))


def term(packet, formula):
    x = ["arg", formula["field"]]
    if "rate" not in formula:
        return x
    charge = ["mul", formula["rate"], x]
    if packet["family"] == "returns":
        charge = ["round_half_up", charge, packet["divisor"]]
        deduct = ["and", ["gt", x, 0], ["not", ["arg", "exempt"]]]
        charge = ["max", 0, ["sub", charge, ["if", deduct, packet["rebate"], 0]]]
    return ["add", packet["base"], charge]


def execute(expr, args):
    return evaluate(expr, args, {k: "bool" if type(v) is bool else "int" for k, v in args.items()})


def routing(mode, planner, method):
    if mode.policy in {"strong", "relevant"}:
        return mode.policy
    if planner == "public":
        return "strong"
    disabled = mode.policy == "off" or (mode.policy == "choice_off" and method == "choose")
    return "plugin_off" if disabled else "plugin"


def baseline(method, policy, args):
    """Независимо проверяем фактическую простую стратегию и выключение плагина."""
    if method == "publish":
        return public.publish(**args)
    if policy != "relevant":
        return public.choose(**args)
    p = args["packet"]
    live = public.hypotheses(**args)
    if len(live) <= 1:
        return public.plan(p, live)
    scored = [(len({public.evaluate(p, f, probe["x"]) for f in live}), -i, probe)
              for i, probe in enumerate(public.remaining(p, args["observations"]))]
    return public.plan(p, live, max(scored)[2])
