"""Синтетические маршруты сборки и закрытый набор кодеков. Никаких внешних данных."""
from __future__ import annotations

from itertools import permutations
import random
import re

from continuum_next.ledger import canonical

ARMS = ("memo", "graph", "records", "rules", "table")
PHASES = ("initial", "corrected")
RUNNERS = "ABCD"
GROUPS = {"route": ("node", "ram", "minutes"), "check": ("needs", "stance", "withdrawn"),
          "proof": ("evidence", "source")}
DESIGNS = {
    "layout": ["rows", "columns"],
    "order": ["/".join(order) for order in permutations(GROUPS)],
    "partition": ["all", "node", "stance"],
    "flags": ["plain", "symbols"],
}
SOURCE = re.compile(r"\bS[0-9A-F]{8}\b")


def validate_design(design: dict) -> None:
    if not isinstance(design, dict) or set(design) != set(DESIGNS) or any(
        design[key] not in choices for key, choices in DESIGNS.items()
    ):
        raise ValueError("invalid table design")


def world(index: int, *, application: bool = False) -> dict:
    """Эталон задан конструкцией мира, не состояниями Store и не интерпретатором правил."""
    if type(index) is not int or not 0 <= index < 10000:
        raise ValueError("case must be an integer in 0..9999")
    seed = (113000 if application else 52100) + index
    rng = random.Random(seed)
    fast, other, fallback, spare = rng.sample(RUNNERS, 4)
    a, b, c = rng.sample("KLM", 3)
    parents = {"T": [a, b], fast: ["T"], other: [a], fallback: [c], spare: [b, c]}
    ram = {fast: 3, fallback: 4, other: rng.randint(5, 10), spare: rng.randint(5, 10)}
    minutes = dict(zip([fast, other, fallback, spare], sorted(rng.sample(range(3, 42), 4))))
    initial, changes = [], []
    sources = {}

    def evidence(node: str, suffix: str = "", stance: str = "supports") -> dict:
        key = "e" + node + suffix
        sources[key] = f"S{rng.getrandbits(32):08X}"
        return {"kind": "evidence", "id": key, "claim": node, "stance": stance,
                "source": sources[key], "text": "synthetic build check"}

    variant = index % 4
    for node in "KLMT" + RUNNERS:
        initial.append({"kind": "claim", "id": node, "requires": parents.get(node, []),
                        "text": f"{ram[node]} {minutes[node]}" if node in RUNNERS else "gate"})
        if not (variant == 3 and node == a):
            initial.append(evidence(node))
    if variant == 0:
        changes.extend([evidence(a, "fail", "contradicts"), evidence(a, "extra")])
    elif variant == 1:
        changes.append({"kind": "withdraw", "target": "e" + a, "reason": "incorrect test image"})
    else:
        initial.append(evidence(a, "fail", "contradicts"))
        changes.append({"kind": "withdraw", "target": "e" + a + "fail", "reason": "bad test image"})
        if variant == 3:
            changes.append(evidence(a))
    if len(set(sources.values())) != len(sources):
        raise ValueError("duplicate source id")

    budgets = rng.sample(range(5, 11), 2)
    case = {"id": index, "seed": seed, "split": "apply" if application else "train" if index < 4 else "holdout"}
    order = rng.sample(ARMS, len(ARMS))
    for phase, budget, entries in zip(PHASES, budgets, [initial, changes]):
        available = (phase == "initial") == (variant < 2)
        usable = RUNNERS if available else [fallback, spare]
        proofs = [fast, "T", a, b] if available else [fallback, c]
        expected = {"eligible": sorted(n for n in usable if ram[n] <= budget),
                    "selected": fast if available else fallback,
                    "sources": sorted(sources["e" + n] for n in proofs)}
        case[phase] = {"entries": entries, "query": {"ram_budget": budget}, "expected": expected,
                       "order": order if phase == "initial" else order[::-1]}
    return case


def facts(packet: dict) -> list[dict]:
    """Проекция только из фактически открытой ревизии handoff."""
    claims = {c["id"]: c for c in packet["claims"]}
    rows = []
    for obs in packet["evidence"]:
        claim = claims[obs["claim"]]
        ram, minutes = (0, 0) if claim["text"] == "gate" else map(int, claim["text"].split())
        rows.append({"node": claim["id"], "needs": claim["requires"], "ram": ram, "minutes": minutes,
                     "evidence": obs["id"], "source": obs["source"], "stance": obs["stance"],
                     "withdrawn": obs["withdrawal"] is not None})
    return sorted(rows, key=lambda row: row["evidence"])


def _table(rows: list[dict], design: dict) -> dict:
    validate_design(design)
    fields = [k for name in design["order"].split("/") for k in GROUPS[name]]
    blocks = {}
    compact = design["flags"] == "symbols"
    for row in rows:
        key = row.get(design["partition"], "all")
        if compact:
            row = row | {"stance": "+" if row["stance"] == "supports" else "-",
                         "withdrawn": int(row["withdrawn"])}
        blocks.setdefault(key, []).append([row[k] for k in fields])
    if design["layout"] == "columns":
        blocks = {k: list(map(list, zip(*v))) for k, v in blocks.items()}
    return {"layout": design["layout"], "fields": fields, "blocks": blocks,
            "flags": "+ supports; - contradicts; 1 withdrawn; 0 live" if compact else "plain"}


def encode(arm: str, rows: list[dict], design: dict) -> dict:
    if arm == "records":
        return {"records": rows}
    if arm == "table":
        return _table(rows, design)
    nodes = {r["node"]: {k: r[k] for k in ("ram", "minutes", "needs")} for r in rows}
    if arm == "graph":
        return {"nodes": {n: {"ram": v["ram"], "minutes": v["minutes"]} for n, v in nodes.items()},
                "requires_edges": [[n, p] for n, v in nodes.items() for p in v["needs"]],
                "evidence_edges": [{k: r[k] for k in ("evidence", "node", "source", "stance", "withdrawn")}
                                   for r in rows]}
    if arm == "rules":
        rules = {}
        for node, attributes in nodes.items():
            positive, negative = [], []
            for r in rows:
                if r["node"] == node:
                    (positive if r["stance"] == "supports" else negative).append(r["evidence"])
            rules[node] = {"all": attributes["needs"], "any_live": positive, "none_live": negative,
                           "ram": attributes["ram"], "minutes": attributes["minutes"]}
        return {"enable_if": rules,
                "checks": {r["evidence"]: {"source": r["source"], "live": not r["withdrawn"]} for r in rows}}
    raise ValueError("unknown machine representation")


def decode(arm: str, view: dict) -> list[dict]:
    if arm == "records":
        rows = view["records"]
    elif arm == "graph":
        rows = []
        for edge in view["evidence_edges"]:
            node = edge["node"]
            parents = [p for n, p in view["requires_edges"] if n == node]
            rows.append(edge | view["nodes"][node] | {"needs": parents})
    elif arm == "table":
        rows = []
        for block in view["blocks"].values():
            for values in (zip(*block, strict=True) if view["layout"] == "columns" else block):
                row = dict(zip(view["fields"], values, strict=True))
                if view["flags"] != "plain":
                    row["stance"] = {"+": "supports", "-": "contradicts"}[row["stance"]]
                    row["withdrawn"] = {0: False, 1: True}[row["withdrawn"]]
                rows.append(row)
    elif arm == "rules":
        rows = []
        for node, rule in view["enable_if"].items():
            for key, stance in [("any_live", "supports"), ("none_live", "contradicts")]:
                for evidence in rule[key]:
                    check = view["checks"][evidence]
                    rows.append({"node": node, "ram": rule["ram"], "minutes": rule["minutes"],
                                 "needs": rule["all"], "evidence": evidence, "stance": stance,
                                 "source": check["source"], "withdrawn": not check["live"]})
    else:
        raise ValueError("unknown machine representation")
    return sorted(rows, key=lambda r: r["evidence"])


def solve(rules: dict, query: dict) -> dict:
    """Фиксированная семантика all/any_live/none_live. Вход — только данные."""
    clauses = rules["enable_if"]
    live = {k: v["source"] for k, v in rules["checks"].items() if v["live"]}
    proofs = {}
    for _ in range(len(clauses)):
        for node, rule in clauses.items():
            support = live.keys() & rule["any_live"]
            if (node not in proofs and support and not live.keys() & rule["none_live"]
                    and proofs.keys() >= set(rule["all"])):
                proofs[node] = {live[k] for k in support}.union(*(proofs[p] for p in rule["all"]))
    eligible = sorted(n for n in proofs if n in RUNNERS and clauses[n]["ram"] <= query["ram_budget"])
    best = min(eligible, key=lambda n: clauses[n]["minutes"], default="NONE")
    return {"eligible": eligible, "selected": best, "sources": sorted(proofs.get(best, []))}


def measure(view: dict, rows: list[dict], answer: dict, expected: dict) -> dict:
    wanted = {r["source"] for r in rows}
    present = set(SOURCE.findall(canonical(view)))
    route = sorted(answer["eligible"]) == expected["eligible"] and answer["selected"] == expected["selected"]
    citations = sorted(answer["sources"]) == expected["sources"]
    return {"route": route, "citations": citations, "exact": route and citations,
            "sources": len(wanted), "retained": len(present & wanted), "extra": len(present - wanted)}
