import asyncio
import json
import logging
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from app import state
from app.routes import jobs as jobs_routes
from app.schemas import CreateBatchJobRequest, CreateJobRequest, EditJobRequest
from engine import accounts as account_store
from engine import booking as booking_engine
from engine.profile import TZ_THAI


class TestJobsApiAndTelemetry(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self._prev_env = {
            k: os.environ.get(k)
            for k in (
                "TABLEDECK_SESSIONS_DIR",
                "TABLEDECK_JOBS_FILE",
                "TABLEDECK_HISTORY_FILE",
                "TABLEDECK_DISABLE_TELEGRAM",
            )
        }
        os.environ["TABLEDECK_SESSIONS_DIR"] = str(self.tmp_dir / "sessions")
        os.environ["TABLEDECK_JOBS_FILE"] = str(self.tmp_dir / "jobs.json")
        os.environ["TABLEDECK_HISTORY_FILE"] = str(self.tmp_dir / "history.json")
        os.environ["TABLEDECK_DISABLE_TELEGRAM"] = "1"

        # Reset shared in-memory state cleanly
        state.jobs.clear()
        state.job_tasks.clear()
        state.group_win_events.clear()
        state.editing_job_ids.clear()

        # Create 2 accounts with dummy session files for praao
        account_store.ensure_shop_accounts("praao")
        acc2 = account_store.create_account("praao", "บัญชีแฟน", "0891112222")
        self.acc2_id = acc2["id"]
        for aid in ("default", self.acc2_id):
            sf = account_store.get_account_session_file("praao", aid, for_write=True)
            sf.write_text('{"cookies": [], "origins": []}', encoding="utf-8")

    async def asyncTearDown(self):
        for t in list(state.job_tasks.values()):
            if not t.done():
                t.cancel()
        if state.job_tasks:
            await asyncio.gather(*state.job_tasks.values(), return_exceptions=True)
        state.jobs.clear()
        state.job_tasks.clear()
        state.keep_awake_mgr.reset()

        for k, v in self._prev_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    async def test_batch_distinct_names_per_account_phone_edit_and_retry(self):
        far_date = (datetime.now(TZ_THAI).date() + timedelta(days=20)).strftime("%Y-%m-%d")

        # 1) Create batch of 2 accounts with blank name -> distinct random names + acc2 default_phone
        batch_res = await jobs_routes.api_create_batch_jobs(
            CreateBatchJobRequest(
                shop="praao",
                account_ids=["default", self.acc2_id],
                name="",
                person=8,
                phone="0956354614",  # matches shop default -> acc2 should use its own 0891112222
                target_date=far_date,
                dry_run=False,
                stop_siblings_on_win=True,
            )
        )
        self.assertIsNotNone(batch_res["group_id"])
        self.assertEqual(len(batch_res["jobs"]), 2)
        j1, j2 = batch_res["jobs"]
        self.assertNotEqual(j1["name"], j2["name"], "Blank batch names should be distinct")
        self.assertEqual(j2["phone"], "0891112222")
        self.assertEqual(j1["group_id"], j2["group_id"])

        # Let countdown tasks spin up briefly
        await asyncio.sleep(0.05)

        # 2) Edit j1 in-place
        new_date = (datetime.now(TZ_THAI).date() + timedelta(days=22)).strftime("%Y-%m-%d")
        edited = await jobs_routes.api_edit_job(
            j1["id"],
            EditJobRequest(
                name="ชื่อใหม่ทดสอบ",
                person=12,
                phone="0812345678",
                target_date=new_date,
            ),
        )
        self.assertEqual(edited["name"], "ชื่อใหม่ทดสอบ")
        self.assertEqual(edited["person"], 12)
        self.assertEqual(edited["target_date"], new_date)
        self.assertTrue(edited["id"] in state.job_tasks)

        # 3) Cancel j2 then Retry it
        await jobs_routes.api_cancel_job(j2["id"])
        await asyncio.sleep(0.05)
        self.assertEqual(state.jobs[j2["id"]]["status"], "cancelled")

        retried = await jobs_routes.api_retry_job(j2["id"])
        self.assertNotEqual(retried["id"], j2["id"])
        self.assertEqual(retried["account_id"], self.acc2_id)
        self.assertEqual(retried["person"], 8)

    def test_save_booking_history_persists_telemetry(self):
        log = logging.getLogger("test.hist")
        booking_engine.save_booking_history(
            {"id": "ORD-999", "url": "https://example.com/pay/999"},
            {"_praao": {"chosen_seats": ["RR1", "RR2"]}},
            log,
            shop="praao",
            name="กานต์",
            person=10,
            target_date=date(2026, 12, 20),
            account_id="acc_2",
            account_label="บัญชีแฟน",
            ms=321.4,
            fire_jitter_ms=0.45,
            clock={"offset": 0.012, "rtt_ms": 68.0, "uncertainty_ms": 18.0},
            telemetry={"hold_ms": 145, "cascade_attempts": 1},
        )
        items = state.read_history()
        self.assertEqual(len(items), 1)
        row = items[0]
        self.assertEqual(row["account_id"], "acc_2")
        self.assertEqual(row["account_label"], "บัญชีแฟน")
        self.assertEqual(row["ms"], 321)
        self.assertEqual(row["fire_jitter_ms"], 0.45)
        self.assertEqual(row["clock"]["rtt_ms"], 68.0)
        self.assertEqual(row["telemetry"]["hold_ms"], 145)


if __name__ == "__main__":
    unittest.main()
