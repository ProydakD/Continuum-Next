import asyncio
from contextlib import closing, redirect_stderr, redirect_stdout
import importlib.util
import io
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from continuum_next import Store, cli


class BusyDatabase(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.store = Store(Path(work.name) / "journal.db", actor="user")

    def test_cli_busy_does_not_repeat_writes_or_change_exit_contract(self):
        original = Store._connect
        calls = []

        def quick(store, **kwargs):
            conn = original(store, **kwargs)
            conn.execute("PRAGMA busy_timeout=10")
            conn.set_trace_callback(calls.append)
            return conn

        stderr = io.StringIO()
        stdout = io.StringIO()
        with (closing(sqlite3.connect(self.store.path)) as owner, patch.object(Store, "_connect", quick),
              redirect_stderr(stderr), redirect_stdout(stdout)):
            owner.execute("BEGIN IMMEDIATE")
            code = cli.main(["--db", str(self.store.path), "--actor", "other",
                             "new", "Second", "--objective", "Test", "--next", "Go"])
        self.assertEqual((code, stdout.getvalue()), (2, ""))
        self.assertIn("StorageBusy:", stderr.getvalue())
        self.assertEqual(calls.count("BEGIN IMMEDIATE"), 1)
        self.assertEqual(self.store.audit()["events"], 0)

    def test_primary_and_extended_codes_not_translated_strings(self):
        from continuum_next.store import storage_busy

        exc = sqlite3.OperationalError("database is locked")
        self.assertFalse(storage_busy(exc))
        for code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_BUSY_SNAPSHOT):
            exc.sqlite_errorcode = code
            self.assertTrue(storage_busy(exc))
        exc.sqlite_errorcode = sqlite3.SQLITE_IOERR
        self.assertFalse(storage_busy(exc))


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional mcp extra not installed")
class BusyServer(unittest.TestCase):
    def test_mcp_busy_preserves_generic_error_for_other_codes(self):
        from continuum_next.mcp_server import serve_store, ToolError

        with tempfile.TemporaryDirectory() as work:
            store = Store(Path(work) / "state.db")
            server = serve_store(store, "lab")
            for code, expected in ((sqlite3.SQLITE_BUSY, "StorageBusy:"), (sqlite3.SQLITE_IOERR, "run audit")):
                exc = sqlite3.OperationalError("private path")
                exc.sqlite_errorcode = code
                with (patch.object(store, "status", side_effect=exc), self.assertRaises(ToolError) as error):
                    asyncio.run(server.call_tool("continuum_status", {}))
                self.assertIn(expected, str(error.exception))
                self.assertNotIn("private path", str(error.exception))
