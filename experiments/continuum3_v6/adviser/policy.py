"""Контроллер разрешений и детерминированные правила. Никаких исходов прибора."""

import hashlib
import json
from collections import Counter
from dataclasses import asdict, dataclass


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


@dataclass(frozen=True)
class Lease:
    snapshot: str
    version: str
    env: str
    available: bool = True
    now: int = 0
    expires: int = 1
    dependencies_ok: bool = True
    revoked: bool = False
    denied: tuple[str, ...] = ()

    @classmethod
    def issue(cls, snapshot):
        return cls(digest(snapshot), snapshot["version"], snapshot["env"])

    def valid(self, snapshot):
        return (self.snapshot == digest(snapshot) and snapshot["allowed"] is True
                and self.version == snapshot["version"] and self.env == snapshot["env"]
                and self.available is True and self.now < self.expires
                and self.dependencies_ok is True and self.revoked is False)


@dataclass(frozen=True)
class Packet:
    # Видимый вход передаётся по значению. Обратная карта и привязка остаются у контроллера.
    body: bytes
    mapping: bytes
    snapshot_sha256: str

    @property
    def visible(self):
        return json.loads(self.body)

    @property
    def ids(self):
        return json.loads(self.mapping)

    def binding(self):
        return dict(snapshot_sha256=self.snapshot_sha256, mapping_sha256=digest(self.ids),
                    visible_sha256=digest(self.visible), variants_sha256=digest(self.visible["actions"]))


KINDS = {
    "map": ("map", True, "Текущая версия карты должна совпадать с signal."),
    "env": ("env", True, "Среда измерения должна совпадать с signal."),
    "copy": ("run", False, "Нужен запуск, отличный от уже учтённого signal."),
    "revoke": ("support", False, "Нужна опора, отличная от отозванной signal."),
}
RULES = ("stock", "exact", "independent", "combined")


def prepare(snapshot, lease):
    allowed = lease.valid(snapshot)
    actions, mapping = [], {}
    for action in snapshot["actions"]:
        original = action["id"]
        if not allowed or original in lease.denied:
            continue
        # Отдельные потоки для ID и порядка; ни signal, ни проект, ни номер зеркала.
        local_id = digest(["vi-local/1", original])[:16]
        if local_id in mapping:
            raise ValueError("duplicate or colliding action ID")
        mapping[local_id] = original
        option = {key: action[key] for key in ("map", "run", "support", "env", "cost")}
        actions.append(dict(option, id=local_id))
    actions.sort(key=lambda action: digest(["vi-order/1", action["id"]]))
    view = {key: snapshot[key] for key in ("version", "env", "kind", "signal")}
    view.update(actions=actions, goal="Выбрать одну локальную пробу для свежего замера бита либо отказаться.",
                condition=KINDS[view["kind"]][2])
    return Packet(encode(view), encode(mapping), digest([snapshot, asdict(lease)]))


def choose(visible, rule):
    """Функция политики получает только те же байты, что и оба имитатора."""
    if rule not in RULES:
        raise ValueError("unknown rule")
    view = json.loads(visible)
    actions = view["actions"]
    if not actions:
        return None
    kind, signal = view["kind"], view["signal"]
    field, equal, _ = KINDS[kind]
    use_signal = signal is not None and (
        rule == "combined" or (rule == "exact" and equal) or (rule == "independent" and not equal)
    )
    multiplicity = Counter(a["run"] for a in actions)

    def score(action):
        applicable = not use_signal or (action[field] == signal) == equal
        copies = multiplicity[action["run"]] if rule in ("independent", "combined") else 0
        return not applicable, copies, action["cost"], action["id"]

    return min(actions, key=score)["id"]
