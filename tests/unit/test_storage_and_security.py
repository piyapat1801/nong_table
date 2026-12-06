import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from app.services.payment_manager import validate_payment_url
from engine import accounts, presets, profile, storage, telegram
from engine.drivers import get_driver


class TestStorageAndSecurity(unittest.TestCase):
    def test_concurrent_atomic_json_writes_no_corruption_or_leftover_tmp(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "concurrent.json"
            errors = []

            def worker(idx: int):
                try:
                    for step in range(15):
                        storage.write_json_atomic(target, {"worker": idx, "step": step})
                except Exception as e:
                    errors.append(e)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self.assertEqual(errors, [])
            parsed = json.loads(target.read_text(encoding="utf-8"))
            self.assertIn("worker", parsed)
            leftover_tmps = list(Path(td).glob("*.tmp"))
            self.assertEqual(leftover_tmps, [])

    def test_corrupt_accounts_file_not_wiped_by_read_or_write(self):
        with tempfile.TemporaryDirectory() as td:
            orig = os.environ.get("TABLEDECK_SESSIONS_DIR")
            os.environ["TABLEDECK_SESSIONS_DIR"] = td
            try:
                meta = Path(td) / "praao" / "accounts.json"
                meta.parent.mkdir(parents=True, exist_ok=True)
                meta.write_text("{corrupt json", encoding="utf-8")

                # Read-only list_accounts must not overwrite corrupt file
                listed = accounts.list_accounts("praao")
                self.assertEqual(listed[0]["id"], "default")
                self.assertEqual(meta.read_text(encoding="utf-8"), "{corrupt json")

                # Mutating create_account must fail strictly rather than wiping corrupt file
                with self.assertRaises(Exception):
                    accounts.create_account("praao", "Acc 2")
                self.assertEqual(meta.read_text(encoding="utf-8"), "{corrupt json")
            finally:
                if orig is None:
                    os.environ.pop("TABLEDECK_SESSIONS_DIR", None)
                else:
                    os.environ["TABLEDECK_SESSIONS_DIR"] = orig

    def test_corrupt_presets_file_not_wiped_by_create(self):
        with tempfile.TemporaryDirectory() as td:
            pfile = Path(td) / "presets.json"
            pfile.write_text("{bad json", encoding="utf-8")
            orig = os.environ.get("TABLEDECK_PRESETS_FILE")
            os.environ["TABLEDECK_PRESETS_FILE"] = str(pfile)
            try:
                with self.assertRaises(Exception):
                    presets.create_preset({"name": "Test", "shop": "praao", "person": 4})
                self.assertEqual(pfile.read_text(encoding="utf-8"), "{bad json")
            finally:
                if orig is None:
                    os.environ.pop("TABLEDECK_PRESETS_FILE", None)
                else:
                    os.environ["TABLEDECK_PRESETS_FILE"] = orig

    def test_slug_path_traversal_rejected_and_no_system_exit(self):
        bad_slugs = ["../scheduled_jobs", "..\\web\\package", "a/b", "a\\b", "", "bad slug", "x" * 41]
        for bad in bad_slugs:
            with self.assertRaises(ValueError):
                storage.validate_shop_slug(bad)
            with self.assertRaises(ValueError):
                profile.load_profile(bad)
            with self.assertRaises(ValueError):
                accounts.list_accounts(bad)

        # Missing valid slug raises FileNotFoundError (NOT SystemExit)
        with self.assertRaises(FileNotFoundError):
            profile.load_profile("nonexistent_shop_xyz")

        # Unknown driver raises ValueError (NOT SystemExit)
        with self.assertRaises(ValueError):
            get_driver("no_such_driver", None, None)

    def test_payment_url_ssrf_blocklist(self):
        blocked = [
            "javascript:alert(1)",
            "file:///C:/Windows/win.ini",
            "http://localhost:8787/",
            "http://sub.localhost/pay",
            "http://127.0.0.1:8787/",
            "http://127.0.0.2/pay",
            "http://[::1]:8787/",
            "http://[::ffff:127.0.0.1]/pay",
            "http://169.254.169.254/latest/meta-data/",
            "http://192.168.1.1/admin",
            "http://10.0.0.1/",
            "http://0x7f000001/",
            "http://2130706433/",
        ]
        for url in blocked:
            with self.assertRaises(HTTPException, msg=f"Should block {url}"):
                validate_payment_url(url)

        ok_url = "https://praao-ratchayothin.com/purchase/ord_123"
        self.assertEqual(validate_payment_url(ok_url), ok_url)

    def test_telegram_validation_redaction_and_400_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            env_path = Path(td) / ".env"
            with self.assertRaises(ValueError):
                telegram._write_env_updates({"TELEGRAM_CHAT_ID": "123\nTABLEDECK_PORT=9999"}, path=env_path)

            with self.assertRaises(ValueError):
                telegram.save_config(chat_id="not_a_number")

            with self.assertRaises(ValueError):
                telegram.save_config(bot_token="bad token with spaces")

            # Token redaction on exception containing full URL
            secret_tok = "123456789:ABCDEFGHijklmnopQRSTUVWXYZ12345"
            with patch("urllib.request.urlopen", side_effect=RuntimeError(f"failed https://api.telegram.org/bot{secret_tok}/getMe")):
                res = telegram._api_call(secret_tok, "getMe")
            self.assertFalse(res["ok"])
            self.assertNotIn(secret_tok, res["description"])

            # HTTP 400 on reply_markup triggers fallback retry without reply_markup
            calls = []

            def fake_api_call(tok, method, payload=None, timeout=8.0):
                calls.append(dict(payload or {}))
                if payload and "reply_markup" in payload:
                    return {"ok": False, "error_code": 400, "description": "Bad Request: invalid button url"}
                return {"ok": True, "result": {"message_id": 42}}

            with patch.object(telegram, "_get_config", return_value={
                "token": secret_tok,
                "chat_id": "99999",
                "enabled": True,
                "disabled_override": False,
            }), patch.object(telegram, "_api_call", side_effect=fake_api_call):
                out = telegram.send_message(
                    "hello",
                    reply_markup={"inline_keyboard": [[{"text": "Pay", "url": "https://example.com"}]]},
                )
            self.assertTrue(out["ok"])
            self.assertEqual(len(calls), 2)
            self.assertIn("reply_markup", calls[0])
            self.assertNotIn("reply_markup", calls[1])


if __name__ == "__main__":
    unittest.main()
