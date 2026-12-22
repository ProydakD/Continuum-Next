"""Регрессия: один согласованный GET, без генераций и раскрытия ответа сервера."""
from importlib.util import find_spec
import shutil
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from . import budget, reader_access as access
from .protocol import encode, load


@unittest.skipUnless(find_spec("httpx"), "optional pilot transport")
class Access(unittest.TestCase):
    def setUp(self):
        import httpx

        self.httpx = httpx
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network")))
        self.enterContext(patch.dict("os.environ", {"OPENAI_API_KEY": "fixture-only"}))
        self.get = self.enterContext(patch.object(httpx, "get"))
        self.enterContext(patch.object(httpx, "post", side_effect=AssertionError("generation")))

    def test_only_public_error_categories(self):
        self.get.return_value = self.httpx.Response(403, json={"error": {
            "message": "fixture-only", "code": "insufficient_permissions", "type": "fixture-only"}})
        self.assertEqual(access.metadata(), dict(error="http", status=403, code="insufficient_permissions"))
        self.get.return_value = self.httpx.Response(502, text="fixture-only")
        self.assertEqual(access.metadata(), dict(error="http", status=502))
        self.get.return_value = self.httpx.Response(200, json=dict(object="model", id="other"))
        self.assertEqual(access.metadata(), dict(error="unexpected_metadata", status=200))
        self.get.side_effect = self.httpx.ConnectError("fixture-only")
        self.assertEqual(access.metadata(), dict(error="ConnectError"))

    def test_probe_binds_original_and_cannot_repeat(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "reader"
        shutil.copytree(access.FOLDER, root, ignore=shutil.ignore_patterns("offline", "continuation"))
        self.enterContext(patch.object(access, "FOLDER", root))
        started = load(root / "live/start.json")["start"]
        self.enterContext(patch("time.time", return_value=started + 500))
        reserve = root / "continuation/access.reserve"

        def get(url, **options):
            self.assertEqual(load(reserve)["plan"]["generations"], 0)
            self.assertEqual(url, "https://api.openai.com/v1/models/" + budget.MODEL)
            self.assertFalse(options["trust_env"] or options["follow_redirects"])
            return self.httpx.Response(200, json=dict(object="model", id=budget.MODEL, other="fixture-only"))

        self.get.side_effect = get
        pin = access.check("plan")["digest"]
        with self.assertRaisesRegex(ValueError, "approval"):
            access.check("probe", "wrong")
        self.get.assert_not_called()
        receipt = access.check("probe", pin)
        self.assertEqual(receipt["result"], dict(model=budget.MODEL, status=200))
        self.assertNotIn("fixture-only", encode(receipt))
        self.assertEqual(receipt, access.check("audit"))
        with self.assertRaises(FileExistsError):
            access.check("probe", pin)
        (root / "live/slot-01.reserve").touch()
        with self.assertRaisesRegex(ValueError, "journal drift"):
            access.check("probe", pin)
        self.get.assert_called_once()
