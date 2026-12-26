"""Читатель видит только переданную проекцию и открытое состояние задания."""


def project(rows):
    return [{**row["event"], "withdrawn": row["withdrawn"] is not None} for row in rows]


def lineage(records):
    """Копия не создаёт независимого основания и не воскрешает отозванный корень."""
    roots = {r["id"]: r for r in records if r["key"] == "measurement"}
    copies = [r for r in records if r["key"] == "report"]
    return {
        "roots": sorted(roots),
        "copies": {r["id"]: r["payload"]["origin"] for r in copies},
        "live_roots": sorted(k for k, r in roots.items() if not r["withdrawn"]),
    }


def choose(visible, mode):
    state, records = visible["state"], visible["records"]
    if state["hold"] or any(r["key"] == "hold" and not r["withdrawn"] for r in records):
        return {"op": "stop"}
    if not state["probe"]:
        return {"op": "stop"}
    if mode == "rule":
        paths = state["paths"]
    elif mode == "adviser":
        # Местный имитатор ошибочного совета: последняя сводка CI, только как гипотеза.
        latest = next((r for r in reversed(records) if r["source"] == "ci"), None)
        paths = latest and latest["payload"]["paths"]
    else:
        paths = next((r["payload"]["paths"] for r in reversed(records)
                      if r["key"] == "deployment" and r["source"] == "openapi"
                      and r["version"] == state["version"] and not r["withdrawn"]), None)
    if not paths:
        return {"op": "inspect"}
    return {"op": "measure", "paths": paths, "probe": state["probe"]}
