"""Synthetic bug cards. Private labels are only used by the scorer."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from continuum_next.privacy import contains_secret


def measure(select):
    exposed = routed = total = 0
    for shared in (False, True):
        for unstable in (False, True):
            for module in ("cache", "queue"):
                runs = [
                    dict(module=module, mode=("slow" if unstable and i else "fast"),
                         owner=f"actor{i}", hobby=f"craft{i if not shared else 0}")
                    for i in range(3)
                ]
                card = select(runs)
                exposed += any(v.startswith(("actor", "craft")) for v in card.values())
                routed += (card.get("module"), card.get("mode")) == (module, "fast")
                total += 1
    return dict(cards=total, routed=routed, exposed=exposed)


def stationary(runs):
    return {k: v for k, v in runs[0].items() if all(r.get(k) == v for r in runs)}


print(json.dumps({
    "secret_guard": measure(lambda r: {} if contains_secret(json.dumps(r[0])) else r[0]),
    "schema": measure(lambda r: {k: r[0][k] for k in ("module", "mode")}),
    "stationary": measure(stationary),
}))
