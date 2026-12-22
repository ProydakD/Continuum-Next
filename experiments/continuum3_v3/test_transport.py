"""Заменён HTTP-граница, не координатор и не проверка резерва."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import l, pilot, transport
from .codec import wire


class Delivery(unittest.TestCase):
    def test_reserved_and_never_resent(self):
        import httpx
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text("OPENAI_API_KEY=dummy-local-only\n", encoding="utf-8")
            folder = root / "experiment"
            pin = pilot.operation("prepare", folder)["plan"]
            _, slots = l.inspect(folder)
            body = slots[0]["request"]
            with self.assertRaises(ValueError):
                pilot.operation("run", folder)
            with self.assertRaises(FileNotFoundError):
                transport._project_request(folder, pin, body)

            def fake(url, **options):
                self.assertEqual(url, "https://api.openai.com/v1/responses")
                self.assertEqual(options["content"], wire(body).encode())
                self.assertFalse(options["follow_redirects"])
                self.assertFalse(options["trust_env"])
                self.assertTrue((folder / "external/slot-00.reserve").is_file())
                return httpx.Response(200, json=dict(status="completed", model="gpt-6-luna",
                    usage=dict(input_tokens=123, output_tokens=20, input_tokens_details=dict(cached_tokens=1)),
                    output=[dict(type="message", content=[dict(type="output_text", text=wire(l.simulate(body)))])]))

            with patch.object(transport, "ROOT", root), patch.object(httpx, "post", side_effect=fake) as mock:
                with patch.object(transport, "send", side_effect=transport._project_request):
                    result = pilot.operation("run", folder, pin, True, 1)
                    self.assertEqual(result["completed"], 1)
                    self.assertEqual(pilot.operation("status", folder)["attempts"], 1)
                    with self.assertRaises(ValueError):
                        transport._project_request(folder, pin, body)
                    with self.assertRaises(ValueError):
                        pilot.operation("audit", folder)
                    self.assertEqual(mock.call_count, 1)
            for path in folder.rglob("*"):
                if path.is_file():
                    self.assertNotIn(b"dummy-local-only", path.read_bytes())
