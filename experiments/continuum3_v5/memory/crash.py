"""Контрольный процесс для одноразовой БД: выход на границе native COMMIT."""

import json
import os
from pathlib import Path
import sqlite3
import sys

from continuum_next import Store

from .journal import Journal


def main(path, phase):
    if not Path(path).is_file() or phase not in ("before", "after"):
        raise ValueError("expected an initialized disposable database and before|after")
    event = json.load(sys.stdin)
    active = False

    def boundary(frame, kind, value):
        nonlocal active
        if frame.f_code is Store.checkpoint_task.__code__:
            if kind in ("call", "return"):
                active = kind == "call"
        if not active or kind not in ("c_call", "c_return"):
            return
        connection = getattr(value, "__self__", None)
        if not isinstance(connection, sqlite3.Connection) or value.__name__ != "commit":
            return
        if phase == "before" and kind == "c_call" and connection.in_transaction:
            os._exit(71)
        if phase == "after" and kind == "c_return" and not connection.in_transaction:
            os._exit(72)

    with Journal(path) as journal:
        sys.setprofile(boundary)
        try:
            journal.apply(event)
        finally:
            sys.setprofile(None)
    raise RuntimeError("no checkpoint commit observed; supply a fresh event on CPython")


if __name__ == "__main__":
    main(*sys.argv[1:])
