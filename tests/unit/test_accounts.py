import json
import os
import tempfile
import unittest
from pathlib import Path

from engine import accounts


class DummyProfile:
    def __init__(self, slug="praao", default_phone="0950000000"):
        self.slug = slug
        self.defaults = {"phone": default_phone}


class TestAccounts(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._prev_env = os.environ.get("TABLEDECK_SESSIONS_DIR")
        os.environ["TABLEDECK_SESSIONS_DIR"] = self._tmp.name
        self.sdir = Path(self._tmp.name)

    def tearDown(self):
        if self._prev_env is None:
            os.environ.pop("TABLEDECK_SESSIONS_DIR", None)
        else:
            os.environ["TABLEDECK_SESSIONS_DIR"] = self._prev_env
        self._tmp.cleanup()

    def test_legacy_migration_is_non_destructive(self):
        legacy_file = self.sdir / "praao.json"
        legacy_file.write_text(json.dumps({"cookies": [{"name": "sid"}]}), encoding="utf-8")

        accs = accounts.list_accounts("praao")
        self.assertEqual(len(accs), 1)
        self.assertEqual(accs[0]["id"], "default")

        migrated = accounts.get_account_session_file("praao", "default")
        self.assertEqual(migrated, self.sdir / "praao" / "default.json")
        self.assertTrue(migrated.exists())
        self.assertTrue(legacy_file.exists(), "Legacy session file must remain intact")
        self.assertEqual(json.loads(migrated.read_text(encoding="utf-8")), {"cookies": [{"name": "sid"}]})

    def test_crud_and_guards(self):
        created = accounts.create_account("praao", "บัญชีแฟน", "0891234567")
        self.assertTrue(created["id"].startswith("acc_"))
        self.assertEqual(created["label"], "บัญชีแฟน")
        self.assertEqual(created["default_phone"], "0891234567")

        updated = accounts.update_account("praao", created["id"], label="บัญชีสำรอง", default_phone="0819999999")
        self.assertEqual(updated["label"], "บัญชีสำรอง")
        self.assertEqual(updated["default_phone"], "0819999999")

        with self.assertRaises(ValueError):
            accounts.delete_account("praao", "default")

        with self.assertRaises(ValueError):
            accounts.normalize_account_id("../evil")

        sess = accounts.get_account_session_file("praao", created["id"], for_write=True)
        sess.write_text("{}", encoding="utf-8")
        self.assertTrue(accounts.delete_account("praao", created["id"]))
        self.assertFalse(sess.exists())
        self.assertIsNone(accounts.get_account("praao", created["id"]))

    def test_resolve_phone_priority(self):
        prof = DummyProfile(default_phone="0950000000")
        acc = {"default_phone": "0891111111"}
        self.assertEqual(accounts.resolve_phone(prof, acc, "0812222222"), "0812222222")
        self.assertEqual(accounts.resolve_phone(prof, acc, ""), "0891111111")
        self.assertEqual(accounts.resolve_phone(prof, {"default_phone": ""}, None), "0950000000")

    def test_pick_distinct_random_names(self):
        pool = ["กานต์", "ภูมิ", "ณัฐ"]
        picked = accounts.pick_distinct_random_names(pool, 3)
        self.assertEqual(len(picked), 3)
        self.assertEqual(len(set(picked)), 3)

        picked_more = accounts.pick_distinct_random_names(pool, 5)
        self.assertEqual(len(picked_more), 5)
        self.assertEqual(len(set(picked_more)), 5)


if __name__ == "__main__":
    unittest.main()
