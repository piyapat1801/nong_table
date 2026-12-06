import os
import tempfile
import unittest
from pathlib import Path

from engine import presets


class TestPresets(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._prev_env = os.environ.get("TABLEDECK_PRESETS_FILE")
        os.environ["TABLEDECK_PRESETS_FILE"] = str(Path(self._tmp.name) / "presets.json")

    def tearDown(self):
        if self._prev_env is None:
            os.environ.pop("TABLEDECK_PRESETS_FILE", None)
        else:
            os.environ["TABLEDECK_PRESETS_FILE"] = self._prev_env
        self._tmp.cleanup()

    def test_create_list_filter_delete(self):
        p1 = presets.create_preset({
            "name": "ศุกร์ 10 คน",
            "shop": "praao",
            "account_ids": ["default", "acc_2"],
            "person": 10,
            "seat_mode": "manual",
            "seat_override": ["rr1", "rr2"],
            "strict_seats": True,
        })
        p2 = presets.create_preset({
            "name": "รัชอาวร์ 4 คน",
            "shop": "ratchhour",
            "person": 4,
        })

        self.assertEqual(p1["seat_override"], ["RR1", "RR2"])
        self.assertEqual(len(presets.list_presets()), 2)
        self.assertEqual(len(presets.list_presets(shop="praao")), 1)
        self.assertEqual(presets.list_presets(shop="ratchhour")[0]["id"], p2["id"])

        self.assertTrue(presets.delete_preset(p1["id"]))
        self.assertFalse(presets.delete_preset("nonexistent"))
        self.assertEqual(len(presets.list_presets()), 1)

    def test_validation(self):
        with self.assertRaises(ValueError):
            presets.create_preset({"name": "   ", "shop": "praao"})
        with self.assertRaises(ValueError):
            presets.create_preset({"name": "ok", "shop": ""})


if __name__ == "__main__":
    unittest.main()
