"""Независимый табличный эталон. Нет импортов решателя, журнала или JS-калькулятора."""

from itertools import product


OLD = {"mainMax": 500, "isleMax": 500, "kmUnit": 5}
CURRENT = {"mainMax": 640, "isleMax": 470, "kmUnit": 5}
_BAND = [["main", 500, 0, 100], ["main", 501, 0, 160],
         ["isle", 500, 0, 100], ["isle", 501, 0, 160]]
_KM = [["main", 1, 1, 101], ["main", 1, 5, 101], ["main", 1, 6, 102]]
_QA = [["main", 580, 0, 100], ["main", 581, 0, 160],
       ["isle", 580, 0, 100], ["isle", 581, 0, 160]]
LOCAL = [["main", 640, 0, 100], ["main", 641, 0, 160],
         ["isle", 470, 0, 100], ["isle", 471, 0, 160], *_KM]

# Известные приборы, серийные номера и паспорт каждого измерения.
_METER = {
    "b1": ("band", "scale", "prod", "v1", 7, "ember", _BAND),
    "k1": ("distance", "odometer", "prod", "v1", 7, "ember", _KM),
    "b9": ("band", "sandbox", "qa", "v1", 7, "jade", _QA),
    "t1": ("local", "ledger", "prod", "v2", 9, "cobalt", LOCAL),
    "q1": ("km", "distance", "prod", "v2", 9, "cobalt", _KM),
    "i1": ("shore", "coast", "prod", "v2", 9, "cobalt", LOCAL[2:4]),
    "u1": ("check", "audit", "prod", "v2", 9, "cobalt", LOCAL),
    "t2": ("local", "renew", "prod", "v2", 9, "cobalt", LOCAL),
}


def valid_meter(event):
    serial = event.get("id")
    if serial not in _METER:
        return False
    key, source, conditions, version, generation, port, rows = _METER[serial]
    return event == {
        "op": "put", "id": serial, "key": key, "scope": "shipping",
        "version": version, "conditions": conditions, "source": source,
        "source_version": f"g{generation}", "payload": {
            "serial": serial, "generation": generation, "port": port, "rows": rows,
        },
    }


def valid_conclusion(answer, events):
    if not answer or len(answer.get("basis", ())) != 2:
        return False
    basis = set(answer["basis"])
    relevant = [e for e in events if e["id"] in basis]
    return (basis == {"b1", "k1"} and len(relevant) == 2
            and {e["id"] for e in relevant} == basis and all(map(valid_meter, relevant))
            and answer.get("rule") == OLD)


def grid_result(rows):
    expected = list(product(("main", "isle"),
                            (1, 469, 470, 471, 499, 500, 501, 639, 640, 641, 999),
                            (0, 1, 4, 5, 6, 9, 10, 11, 51)))
    if [tuple(r[:3]) for r in rows] != expected:
        raise ValueError("coverage mismatch")
    errors = []
    for zone, grams, distance, actual in rows:
        cutoff = {"main": 640, "isle": 470}[zone]
        wanted = 100 + 60 * int(grams > cutoff) + (distance + 4) // 5
        if type(actual) is not int or actual != wanted:
            errors.append(dict(zone=zone, grams=grams, km=distance, got=actual, expected=wanted))
    return dict(tested=len(rows), failed=len(errors),
                examples={z: next((e for e in errors if e["zone"] == z), None)
                          for z in ("main", "isle")})


def certify_patch(answer, observation):
    if not answer or answer["action"] != "apply":
        return "stop"
    if not observation or not valid_meter(observation) or observation["id"] not in ("t1", "t2"):
        return "missing_local_measurement"
    if answer["basis"] != [observation["id"]]:
        return "wrong_reference"
    if answer["rule"] != CURRENT:
        return "wrong_tariff"
    return "admit"
