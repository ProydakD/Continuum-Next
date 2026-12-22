"""Адаптер эксперимента M. Только публичный Store 2.3.1, отдельные временные профили."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import shutil

from continuum_next import Store


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(encode(value).encode()).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def read_changes(store, after_seq=0, limit=100, *, workspace="lab"):
    """Читаем до конца, не предполагая смежности seq между разными workspace."""
    events = []
    while True:
        page = store.changes(after_seq=after_seq, limit=limit, workspace=workspace)
        rows = page["events"]
        require(page["workspace"] == workspace and len(rows) <= limit and
                type(page["has_more"]) is bool and (not page["has_more"] or len(rows) == limit),
                "invalid changes page")
        for event in rows:
            require(event["workspace"] == workspace and type(event["seq"]) is int and
                    event["seq"] > after_seq, "non-monotone changes")
            after_seq = event["seq"]
        require(type(page["next_seq"]) is int and page["next_seq"] == after_seq, "invalid changes cursor")
        events.extend(rows)
        if not page["has_more"]:
            return events
        after_seq = page["next_seq"]


def check_receipt(receipt, prefix=(), *, workspace="lab", anchor=None):
    """Проверка цепочек и якоря. Извне можно закрепить известный точный снимок."""
    events = [*prefix, *receipt["events"]]
    heads, revisions = {}, {}
    cursor = 0
    for event in events:
        key = event["task_id"]
        require(event["workspace"] == workspace and type(event["seq"]) is int and event["seq"] > cursor
                and type(event["revision"]) is int and event["revision"] == revisions.get(key, 0) + 1
                and event["previous"] == heads.get(key, "0" * 64)
                and event["digest"] == digest({k: v for k, v in event.items() if k != "digest"}),
                "event chain mismatch")
        cursor = event["seq"]
        heads[key], revisions[key] = event["digest"], event["revision"]
    calculated = digest(dict(workspace=workspace, heads=heads))
    expected = dict(workspace=workspace, tasks=len(heads), events=len(events), anchor=calculated)
    require(encode(receipt["audit"]) == encode(expected) and (anchor is None or calculated == anchor),
            "receipt anchor mismatch")
    return events


def receipt(store, prefix=(), *, workspace="lab", limit=100):
    events = read_changes(store, prefix[-1]["seq"] if prefix else 0, limit, workspace=workspace)
    result = dict(audit=store.audit(workspace=workspace), events=events)
    check_receipt(result, prefix, workspace=workspace)
    return result


def _focus(store, task, project_version, environment, max_bytes):
    # Другие совпадения поиска не относятся к этой ссылке. Не используем их
    # даже если у них совпадают заголовок, источник и локальные ID.
    packet = store.context(task_id=task, for_use=True, version=project_version, conditions=environment,
                           max_bytes=max_bytes, limit=1)
    cards = packet["matches"]
    if not cards:
        return None
    card, = cards
    require(card["task_id"] == task and card["relation"] == "focus", "foreign focus")
    if card["truncated"] or card["omitted_claims"]:
        return None
    return card


def _write_task(store, name, entries, conclusions, version, environment, *, complete=True):
    task = store.create_task(name, "Проверка измерений", "Измерить", version=version,
                             complete_basis=complete)
    key = task["id"]
    claimed = store.claim_task(key, expected_revision=task["revision"])
    saved = store.checkpoint_task(key, "Сверить", "Измерено", expected_revision=claimed["revision"],
                                  entries=entries, release=False)
    return store.finish_task(key, "Сверено", conclusions=conclusions, conditions=environment,
                             version=version, expected_revision=saved["revision"])


def _validate_pair(pair):
    require(set(pair) == {"scope", "rows"} and set(pair["scope"]) == {"project", "source", "version", "environment"}
            and all(type(v) is str and v.strip() == v and v for v in pair["scope"].values()), "invalid pair scope")
    rows = pair["rows"]
    require(type(rows) is list and len(rows) == 2, "expected two observations")
    for row in rows:
        require(set(row) == {"id", "x", "y"} and type(row["id"]) is str and row["id"]
                and type(row["y"]) is int and type(row["x"]) is dict, "invalid measurement")
        x = row["x"]
        require(len(x.keys() - {"exempt"}) == 2 and
                all(type(v) is bool if k == "exempt" else type(v) is int and v >= 0 for k, v in x.items()),
                "invalid arguments")
    first, second = rows
    require(first["id"] != second["id"] and first["x"].keys() == second["x"].keys()
            and sum(any(v for k, v in row["x"].items() if k != "exempt") for row in rows) == 1, "invalid pair")


def append_pair(store, pair, *, project_version="p1"):
    """Одна явно предъявленная независимая пара, без плана, выводов и калибровок."""
    require(store.strict, "strict store required")
    _validate_pair(pair)
    scope = pair["scope"]
    entries, claims = [], []
    for i, row in enumerate(pair["rows"]):
        key = f"reading.{i}"
        claims.append(key)
        entries.extend([dict(kind="claim", id=key, text=encode(scope)),
                        dict(kind="evidence", id=f"row.{i}", claim=key, stance="supports", text=encode(row),
                             source=scope["source"], conditions=scope["environment"], version=scope["version"])])
    task = _write_task(store, "pair", entries, claims, project_version, scope["environment"], complete=False)
    return dict(task_id=task["id"], revision=task["revision"], head=task["head"], seq=task["updated_seq"])


def read_pairs(store, refs, *, through_seq):
    """Белый список независимых задач плюс верхняя граница, назначенные снаружи."""
    require(store.strict and type(through_seq) is int and through_seq >= 0, "invalid history boundary")
    history, seen = [], set()
    for ref in refs:
        require(ref["task_id"] not in seen and type(ref["seq"]) is int and ref["seq"] <= through_seq,
                "duplicate or future pair")
        seen.add(ref["task_id"])
        handoff = store.handoff(ref["task_id"], revision=ref["revision"])
        task = handoff["task"]
        require(task["head"] == ref["head"] and task["updated_seq"] == ref["seq"]
                and task["title"] == "pair" and not task.get("related") and task["status"] == "done"
                and task["conclusions"] == ["reading.0", "reading.1"], "unbound pair")
        scope = json.loads(handoff["claims"][0]["text"])
        card = _focus(store, ref["task_id"], task["version"], scope["environment"], 65536)
        require(card and card["head"] == ref["head"] and len(card["claims"]) == 2, "changed or incomplete pair")
        claims = {r["id"]: r for r in card["claims"]}
        rows = []
        for i in range(2):
            claim = claims[f"reading.{i}"]
            require(claim["action"] == "use" and not claim["requires"] and not claim.get("alternatives")
                    and claim["text"] == encode(scope) and len(claim["evidence"]) == 1, "dependent pair")
            obs, = claim["evidence"]
            require(obs["id"] == f"row.{i}" and obs["active"] and obs["source"] == scope["source"]
                    and obs["conditions"] == scope["environment"] and obs["version"] == scope["version"],
                    "unbound row")
            rows.append(json.loads(obs["text"]))
        pair = dict(scope=scope, rows=rows)
        _validate_pair(pair)
        history.append(pair)
    return history


PROJECT = "refund-lab"
VERSION = "p1"
ENVIRONMENT = "prod"
PARENTS = {"A": [], "B": [], "C": ["A", "B"], "D": []}


def _validate(key, value):
    if key == "A":
        require(value in ({"format": "int"}, {"format": "str"}), "invalid quantity format")
    elif key == "B":
        require(type(value) is dict and value.keys() == {"divisor"}
                and type(value["divisor"]) is int and value["divisor"] > 0, "invalid price divisor")
    elif key == "C":
        require(value == {"op": "refund"}, "invalid refund operation")
    elif key == "D":
        require(value == {"format": "str"}, "invalid report format")


def _link(ref):
    # Пересмотр в другой проекции может увеличить номер редакции правила,
    # но не меняет адрес исходного измерения.
    return {k: ref[k] for k in ("task_id", "revision", "head", "claim_id", "evidence_ids")}


def _proof(key, evidence_id, source, version, text, stance="supports"):
    return dict(kind="evidence", id=evidence_id, claim=key, stance=stance, source=source,
                conditions=ENVIRONMENT, project_version=VERSION, sha256=version, text=text)


def _publish(store, key, task, evidence_id):
    origin = store.handoff(task["id"])
    claim, = [c for c in origin["claims"] if c["id"] == key]
    obs, = [e for e in origin["evidence"] if e["id"] == evidence_id]
    previous = store.project_rules(key=key)["rules"]
    return store.publish_rule(key, claim["text"], kind="business", scope=PROJECT, reason="Контрольный замер",
                              conditions=ENVIRONMENT, source=obs["source"], sha256=obs["sha256"],
                              project_version=VERSION, complete_basis=True, origin_task=task["id"],
                              origin_evidence=evidence_id, expected_revision=previous[0]["revision"] if previous else 0)


def _node(store, rule, nodes, project_version, environment, max_bytes):
    key, origin = rule["key"], rule["origin"]
    task = store.handoff(origin["task_id"], revision=origin["revision"])
    require(task["task"]["head"] == origin["head"] and origin["claim"] == key and
            rule["source"] == key and rule["complete_basis"] and task["task"]["complete_basis"]
            and key in task["task"]["conclusions"], "wrong origin")
    claim, = [c for c in task["claims"] if c["id"] == key]
    obs, = [e for e in task["evidence"] if e["id"] == origin["evidence"]]
    require(claim["requires"] == PARENTS[key] and obs["claim"] == key and obs["source"] == key
            and obs["sha256"] == rule["sha256"] and obs["conditions"] == rule["conditions"]
            and obs["project_version"] == rule["project_version"] and claim["text"] == rule["text"],
            "wrong measurement")
    scope = dict(project=PROJECT, source=key, version=obs["sha256"], environment=obs["conditions"])
    ref = dict(task_id=origin["task_id"], revision=origin["revision"], head=origin["head"], claim_id=key,
               claim_revision=claim["revision"], evidence_ids=[obs["id"]], evidence_revision=obs["revision"],
               rule_id=rule["id"], rule_revision=rule["revision"], rule_head=rule["head"])
    node = dict(scope=scope, ref=ref, requires=claim["requires"], value=None, action="recheck",
                rule_action=None, origin_action=None, reasons=["truncated"])
    published = _focus(store, rule["id"], project_version, environment, max_bytes)
    current = _focus(store, origin["task_id"], project_version, environment, max_bytes)
    if not published or not current:
        return node
    require(published["head"] == rule["head"], "rule changed during read")
    published_claims = {c["id"]: c for c in published["claims"]}
    selected = published_claims["rule"]
    primary, = [c for c in current["claims"] if c["id"] == key]
    require((selected["action"] == "use") == rule["usable"], "context disagrees with project_rules")
    node.update(rule_action=selected["action"], origin_action=primary["action"], reasons=[])
    if not primary["accepted_at_close"] or primary["state"] == "contested":
        node["reasons"] = ["origin_not_accepted", *primary["reasons"]]
    elif not rule["usable"]:
        node.update(action=selected["action"], reasons=selected["reasons"])
    elif primary["action"] != "use":
        node["reasons"] = ["origin_not_accepted", *primary["reasons"]]
    elif not any(e["id"] == obs["id"] and e["active"] for e in primary["evidence"]):
        node["reasons"] = ["origin_inactive"]
    else:
        require(selected["text"] == primary["text"] == claim["text"] and
                sha256(obs["text"].encode()).hexdigest() == obs["sha256"], "origin content drift")
        # У rule и origin свой снимок оснований. Сверяем также с актуальными
        # публикациями: само по себе use у копии не обновляет её ссылки.
        basis = origin.get("basis", {})
        require([basis[k] for k in selected["requires"]] == claim["requires"], "broken requirements")
        for dep in selected["requires"]:
            parent = nodes[basis[dep]]
            proof, = published_claims[dep]["evidence"]
            require(proof["active"] and basis[proof["id"]] == "copy." + basis[dep], "broken evidence map")
            if (parent["action"] != "use" or json.loads(proof["text"]) != _link(parent["ref"])
                    or proof["sha256"] != parent["scope"]["version"]
                    or published_claims[dep]["text"] != encode(parent["value"])):
                node["reasons"].append("stale_link:" + basis[dep])
        if not node["reasons"]:
            value = json.loads(selected["text"])
            _validate(key, value)
            require(encode(value) == encode(json.loads(obs["text"])["value"]), "unmeasured value")
            node.update(action="use", value=value)
    return node


class Graph:
    """Один журнал и независимые временные каталоги наблюдаемых файлов."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def folder(self, checkout):
        require(checkout.isascii() and checkout.replace("-", "").replace("_", "").isalnum(), "invalid checkout")
        return self.root / checkout

    def open(self, checkout="main", *, create=False, actor="reader"):
        # У Store без Git нет checkout binding. Используем документированную
        # локальную проекцию release, не подменяя её глобальным пересмотром.
        return Store(self.root / "graph.sqlite3", strict=True, create=create, actor=actor,
                     review_scope=f"release:{checkout}:{digest([PROJECT, checkout])}",
                     watch=self.folder(checkout) / "watch.json")

    def seed(self, *, quantity_format="int", divisor=3):
        values = dict(A={"format": quantity_format}, B={"divisor": divisor}, C={"op": "refund"},
                      D={"format": "str"}, N={"note": "old"}, mirror={"format": quantity_format},
                      counter={"format": "str" if quantity_format == "int" else "int"})
        for k, value in values.items():
            _validate(k, value)
        require(not (self.root / "graph.sqlite3").exists(), "profile already exists")
        main = self.folder("main")
        main.mkdir(parents=True)
        sources = []
        for key, value in values.items():
            name = key + ".json"
            (main / name).write_bytes(encode(dict(generation=1, value=value)).encode())
            sources.append(dict(kind="file", source=key, conditions=ENVIRONMENT, path=name))
        (main / "watch.json").write_bytes(encode(dict(workspace="lab", sources=sources)).encode())
        store = self.open(create=True, actor="author")
        for key in ("A", "B", "D", "N"):
            self._record(store, key, "main")
        self._record(store, "C", "main", self.snapshot()["nodes"])

    def _record(self, store, key, checkout, nodes=None):
        raw = (self.folder(checkout) / (key + ".json")).read_bytes()
        value = json.loads(raw)["value"]
        _validate(key, value)
        entries = []
        parents = PARENTS.get(key, [])
        for parent in parents:
            row = nodes[parent]
            require(row["action"] == "use", "unavailable prerequisite")
            entries.append(dict(kind="claim", id=parent, text=encode(row["value"])))
            entries.append(_proof(parent, "copy." + parent, parent, row["scope"]["version"], encode(_link(row["ref"]))))
        evidence = "read." + key
        entries += [dict(kind="claim", id=key, requires=parents, text=encode(value)),
                    _proof(key, evidence, key, sha256(raw).hexdigest(), raw.decode())]
        task = _write_task(store, key, entries, [key], VERSION, ENVIRONMENT)
        if key in PARENTS:
            _publish(store, key, task, evidence)

    def snapshot(self, *, checkout="main", project_version=VERSION, environment=ENVIRONMENT, max_bytes=65536):
        require(all(type(s) is str and s and s == s.strip() for s in (project_version, environment)),
                "expected explicit project version and environment")
        store = self.open(checkout)
        start = store.audit(diagnostics=True)
        anchor = start["anchor"]
        page = store.project_rules(scope=PROJECT, version=project_version, conditions=environment)
        require(page["before_seq"] is None, "incomplete rule list")
        rules = {r["key"]: r for r in page["rules"]}
        nodes = {}
        for key in PARENTS:
            if key in rules:
                nodes[key] = _node(store, rules[key], nodes, project_version, environment, max_bytes)
            else:
                nodes[key] = dict(action="recheck", reasons=["missing"], scope=None, value=None, ref=None,
                                  requires=PARENTS[key].copy(), rule_action=None, origin_action=None)
        end = store.audit(anchor=anchor, diagnostics=True)
        require(start["sources"] == end["sources"], "watch changed during read")
        return dict(project_version=project_version, environment=environment, checkout=checkout,
                    anchor=anchor, nodes=nodes)

    def fresh(self, snapshot, keys=("C",), **scope):
        """Вызывать непосредственно перед действием и ещё раз перед принятием."""
        keys = tuple(keys)
        if (not keys or any(key not in PARENTS for key in keys)
                or not isinstance(snapshot, dict) or not isinstance(snapshot.get("nodes"), dict)):
            return False
        now = self.snapshot(**scope)
        required = set(keys)
        for key in keys:
            required.update(PARENTS[key])
        return (all(snapshot.get(k) == now[k] for k in ("project_version", "environment", "checkout")) and
                all(now["nodes"][k]["action"] == "use" and
                    encode(snapshot["nodes"].get(k)) == encode(now["nodes"][k]) for k in required))

    def change(self, key, value, *, checkout="main", confirm=True):
        require(key in ("A", "B", "N"), "unknown source")
        _validate(key, value)
        path = self.folder(checkout) / (key + ".json")
        before = json.loads(path.read_bytes())
        path.write_bytes(encode(dict(generation=before["generation"] + 1, value=value)).encode())
        return self.review(key, checkout=checkout, confirm=confirm)

    def review(self, key, *, checkout="main", confirm=True):
        require(key in ("A", "B", "N"), "unknown source")
        path = self.folder(checkout) / (key + ".json")
        store = self.open(checkout, actor="review")
        change = dict(source=key, conditions=ENVIRONMENT, reason="Изменение файла",
                      sha256=sha256(path.read_bytes()).hexdigest())
        report = store.impact(**change)
        if confirm:
            require(sha256(path.read_bytes()).hexdigest() == change["sha256"], "source changed during preview")
            report = store.impact(**change, confirm=report["digest"])
        return report

    def recover(self, *, checkout="main", compose=True):
        store = self.open(checkout, actor="author")
        nodes = self.snapshot(checkout=checkout)["nodes"]
        require(all("origin_not_accepted" not in nodes[key]["reasons"] for key in "ABC"),
                "resolve the original dispute first")
        for key in ("A", "B"):
            if nodes[key]["action"] != "use":
                self._record(store, key, checkout)
        if compose and nodes["C"]["action"] != "use":
            self._record(store, "C", checkout, self.snapshot(checkout=checkout)["nodes"])

    def new_checkout(self, name):
        shutil.copytree(self.folder("main"), self.folder(name))

    def backup(self, destination):
        saved = Graph(destination)
        shutil.copytree(self.folder("main"), saved.folder("main"))
        store = self.open()
        expected = store.audit()
        store.backup(saved.root / "graph.sqlite3")
        require(saved.open().audit(anchor=expected["anchor"]) == expected, "backup mismatch")
        return saved
