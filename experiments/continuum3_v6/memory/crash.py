"""Контрольный процесс для одноразовой БД: выход на границе native COMMIT."""

import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys

from .journal import Journal


def run(path, phase, wheel=None, journal_cls=Journal):
    if not Path(path).is_file() or phase not in ("before", "after"):
        raise ValueError("expected an initialized disposable database and before|after")
    event = json.load(sys.stdin)
    active = False

    def boundary(frame, kind, value):
        nonlocal active
        if frame.f_code is checkpoint:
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

    with journal_cls(path, wheel=wheel) as journal:
        checkpoint = journal.store.checkpoint_task.__code__
        sys.setprofile(boundary)
        try:
            journal.apply(event)
        finally:
            sys.setprofile(None)
    raise RuntimeError("no checkpoint commit observed; supply a fresh event on CPython")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("path")
    parser.add_argument("phase", choices=("before", "after"))
    parser.add_argument("--wheel")
    run(**vars(parser.parse_args()))
