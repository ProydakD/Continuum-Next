"""E6: только два локальных доверенных стенда. Не импорт и не API рабочего Store."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256

from continuum_next import ConflictError, IntegrityError, Store, search_index
from continuum_next.store import APPLICATION, SCHEMA


WORKSPACE = "e6-sync"


@dataclass(frozen=True)
class Prefix:
    events: int = 0
    digest: str = sha256(b"").hexdigest()


def _validate(store, db):
    if (type(store) is not Store or store.scope is not None or db.binding or store.watch
            or store.encoder_dir or store.strict or getattr(store, "project", None)):
        raise ValueError("plain lab stores only")
    if (db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION
            or db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA):
        raise IntegrityError("incompatible database")
    if db.execute("SELECT 1 FROM events WHERE workspace<>? LIMIT 1", (WORKSPACE,)).fetchone():
        raise ValueError("expected an isolated e6-sync journal")


def _verified_rows(store, conn):
    _validate(store, conn)
    stream = sha256()
    for seq, row in enumerate(conn.execute("SELECT * FROM events ORDER BY seq"), start=1):
        if row["seq"] != seq:
            raise IntegrityError("non-contiguous journal")
        # Сверяем само событие, а не только сохранённый digest или последнюю задачу.
        event = store._decode(row)
        stream.update(bytes.fromhex(event["digest"]))
        yield row, Prefix(seq, stream.hexdigest())


def _end(store, db) -> Prefix:
    end = Prefix()
    for _, end in _verified_rows(store, db):
        pass
    return end


def transfer(source: Store, receiver: Store, confirmed: Prefix) -> Prefix:
    """Доставить продолжение, не перезаписывая ни одного локального события.

    Перед первой доставкой оба владельца согласуют пустой Prefix(). Если ответ
    потерялся, допустим старый подтверждённый префикс, но не расхождение после него.
    """
    if source.path.samefile(receiver.path):
        raise ValueError("two different files required")
    if not isinstance(confirmed, Prefix) or type(confirmed.events) is not int or confirmed.events < 0:
        raise ValueError("expected a confirmed prefix")
    with source._tx() as src, receiver._tx(write=True) as dst:
        rows = _verified_rows(source, src)
        common = Prefix()
        acknowledged = common == confirmed
        for _, common in _verified_rows(receiver, dst):
            peer = next(rows, None)
            if not peer or peer[1] != common:
                raise ConflictError(f"journal fork or receiver ahead at event {common.events}")
            if common == confirmed:
                acknowledged = True
        if not acknowledged:
            raise ConflictError("unconfirmed prefix; keep both journals")

        end = common
        for row, end in rows:
            dst.execute("""
                INSERT INTO events(seq,workspace,task_id,revision,actor,at,action,request_key,payload,previous,digest)
                VALUES (:seq,:workspace,:task_id,:revision,:actor,:at,:action,:request_key,:payload,:previous,:digest)
            """, dict(row))
        if end != common:
            # В прототипе платим полную цену replay, зато подтверждаем только
            # согласованный с журналом индекс в той же транзакции.
            search_index.rebuild(dst, WORKSPACE, lambda key: receiver._packet(dst, WORKSPACE, key))
            if _end(receiver, dst) != end or not search_index._ready(dst, WORKSPACE):
                raise IntegrityError("replica does not match the source snapshot")
    return end
