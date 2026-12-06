import asyncio
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException

from app import state
from app.routes import accounts as accounts_route
from app.routes import history as history_route
from app.routes import jobs as jobs_route
from app.routes import shops as shops_route
from app.schemas import CreateBatchJobRequest, EditJobRequest, ShopConfigPatch
from app.services import job_runner, login_manager, payment_manager
from engine.profile import TZ_THAI


class TestApiConcurrencyAndSse(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_env = {
            k: os.environ.get(k)
            for k in (
                "TABLEDECK_JOBS_FILE",
                "TABLEDECK_SESSIONS_DIR",
                "TABLEDECK_HISTORY_FILE",
                "TABLEDECK_DISABLE_TELEGRAM",
            )
        }
        os.environ["TABLEDECK_JOBS_FILE"] = str(Path(self.tmp.name) / "jobs.json")
        os.environ["TABLEDECK_SESSIONS_DIR"] = str(Path(self.tmp.name) / "sessions")
        os.environ["TABLEDECK_HISTORY_FILE"] = str(Path(self.tmp.name) / "history.json")
        os.environ["TABLEDECK_DISABLE_TELEGRAM"] = "1"

        state.jobs.clear()
        state.job_tasks.clear()
        state.job_locks.clear()
        state.group_win_events.clear()
        state.editing_job_ids.clear()
        state.active_payments.clear()
        state.payment_locks.clear()
        state.active_logins.clear()
        state.login_locks.clear()
        state.sse_subscribers.clear()

        for acc in ("default", "acc_2"):
            p = Path(self.tmp.name) / "sessions" / "ratchhour" / f"{acc}.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('{"cookies": [], "origins": []}', encoding="utf-8")

    async def asyncTearDown(self):
        for t in list(state.job_tasks.values()):
            if not t.done():
                t.cancel()
        if state.job_tasks:
            await asyncio.gather(*state.job_tasks.values(), return_exceptions=True)
        state.jobs.clear()
        state.job_tasks.clear()
        state.job_locks.clear()
        state.keep_awake_mgr.reset()
        for k, v in self.orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    async def test_concurrent_edit_job_never_spawns_duplicate_runners_and_detaches_group(self):
        # Create a 2-account batch job far in the future
        from engine import accounts as account_store
        acc2 = account_store.create_account("ratchhour", "สำรอง", "0891112222")
        p2 = Path(self.tmp.name) / "sessions" / "ratchhour" / f"{acc2['id']}.json"
        p2.write_text('{"cookies": [], "origins": []}', encoding="utf-8")

        d1 = (datetime.now(TZ_THAI).date() + timedelta(days=14)).strftime("%Y-%m-%d")
        d2 = (datetime.now(TZ_THAI).date() + timedelta(days=16)).strftime("%Y-%m-%d")
        d3 = (datetime.now(TZ_THAI).date() + timedelta(days=17)).strftime("%Y-%m-%d")

        batch = await jobs_route.api_create_batch_jobs(
            CreateBatchJobRequest(
                shop="ratchhour",
                account_ids=["default", acc2["id"]],
                person=4,
                target_date=d1,
                seat_override=["RR1"],
                strict_seats=True,
            )
        )
        jid = batch["jobs"][0]["id"]
        await asyncio.sleep(0.05)

        # Fire 2 concurrent PATCH edits on the same job
        r1, r2 = await asyncio.gather(
            jobs_route.api_edit_job(jid, EditJobRequest(name="EditOne", target_date=d2, seat_override=[])),
            jobs_route.api_edit_job(jid, EditJobRequest(name="EditTwo", target_date=d3)),
        )
        self.assertIn(state.jobs[jid]["name"], ("EditOne", "EditTwo"))
        self.assertIsNone(state.jobs[jid]["group_id"], "Date change must detach stale Race Mode group_id")
        self.assertNotIn("strict_seats", state.jobs[jid]["options"], "Clearing seat_override must clear strict_seats")
        self.assertIn(jid, state.job_tasks)
        self.assertFalse(state.job_tasks[jid].done())

        # Cancel & verify second cancel reports cancelled=False
        c1 = await jobs_route.api_cancel_job(jid)
        self.assertTrue(c1["cancelled"])
        c2 = await jobs_route.api_cancel_job(jid)
        self.assertFalse(c2["cancelled"])

    async def test_history_delete_mismatch_returns_404_instead_of_deleting_wrong_item(self):
        hfile = Path(os.environ["TABLEDECK_HISTORY_FILE"])
        hfile.write_text(
            json.dumps([
                {"booked_at": "2026-12-01T12:00:00+07:00", "order_id": "ord_A", "name": "KeepMe"},
                {"booked_at": "2026-12-02T12:00:00+07:00", "order_id": "ord_B", "name": "AlsoKeep"},
            ]),
            encoding="utf-8",
        )
        with self.assertRaises(HTTPException) as ctx:
            await history_route.api_delete_history(0, booked_at="2026-12-99T00:00:00+07:00", order_id="ord_MISSING")
        self.assertEqual(ctx.exception.status_code, 404)
        remaining = json.loads(hfile.read_text(encoding="utf-8"))
        self.assertEqual(len(remaining), 2, "Must NOT delete positional index when explicit IDs don't match")

    def test_save_jobs_to_disk_preserves_older_active_jobs_beyond_limit(self):
        # 55 newer completed jobs + 1 older active countdown job
        state.jobs["old_active"] = {
            "id": "old_active",
            "status": "countdown",
            "dry_run": False,
            "created_at": "2026-11-01T00:00:00+07:00",
            "logs": [],
        }
        for i in range(55):
            state.jobs[f"done_{i:02d}"] = {
                "id": f"done_{i:02d}",
                "status": "success",
                "dry_run": False,
                "created_at": f"2026-12-01T00:{i:02d}:00+07:00",
                "logs": [],
            }
        state.save_jobs_to_disk()
        saved = json.loads(Path(os.environ["TABLEDECK_JOBS_FILE"]).read_text(encoding="utf-8"))
        saved_ids = {j["id"] for j in saved}
        self.assertIn("old_active", saved_ids)
        self.assertEqual(len(saved), state.MAX_PERSISTED_JOBS)

    async def test_restore_jobs_race_win_shooting_guard_and_malformed_safety(self):
        future_d = (datetime.now(TZ_THAI).date() + timedelta(days=14)).strftime("%Y-%m-%d")
        now_d = datetime.now(TZ_THAI).date().strftime("%Y-%m-%d")
        records = [
            # Won sibling in grp_1
            {
                "id": "win_1",
                "shop": "ratchhour",
                "account_id": "default",
                "group_id": "grp_1",
                "stop_siblings_on_win": True,
                "name": "Winner",
                "person": 4,
                "phone": "0812345678",
                "target_date": future_d,
                "status": "success",
                "dry_run": False,
            },
            # Active sibling in grp_1 -> must become cancelled, NOT restarted
            {
                "id": "sib_2",
                "shop": "ratchhour",
                "account_id": "default",
                "group_id": "grp_1",
                "stop_siblings_on_win": True,
                "name": "Sibling",
                "person": 4,
                "phone": "0812345678",
                "target_date": future_d,
                "status": "countdown",
                "dry_run": False,
            },
            # Crashed mid-shooting -> must become failed, NOT auto-re-fired
            {
                "id": "mid_shoot",
                "shop": "ratchhour",
                "account_id": "default",
                "name": "Shooter",
                "person": 4,
                "phone": "0812345678",
                "target_date": now_d,
                "status": "shooting",
                "dry_run": False,
            },
            # Malformed record -> must become failed, NOT crash server startup
            {
                "id": "corrupt_1",
                "shop": "ratchhour",
                "account_id": "default",
                "person": "not_an_int",
                "target_date": future_d,
                "status": "countdown",
                "dry_run": False,
            },
        ]
        Path(os.environ["TABLEDECK_JOBS_FILE"]).write_text(json.dumps(records), encoding="utf-8")
        job_runner.restore_jobs_from_disk()

        self.assertEqual(state.jobs["sib_2"]["status"], "cancelled")
        self.assertEqual(state.jobs["mid_shoot"]["status"], "failed")
        self.assertEqual(state.jobs["corrupt_1"]["status"], "failed")
        self.assertEqual(len(state.job_tasks), 0)

    async def test_sse_queuefull_sends_close_sentinel(self):
        q: asyncio.Queue = asyncio.Queue(maxsize=2)
        q.put_nowait("old1")
        q.put_nowait("old2")
        state.sse_subscribers.add(q)

        state.broadcast("job_update", {"id": "j1"})
        self.assertNotIn(q, state.sse_subscribers)
        self.assertIsNone(q.get_nowait(), "QueueFull must enqueue None sentinel so SSE client disconnects & resyncs")

    async def test_payment_cleanup_identity_does_not_close_reopened_window(self):
        pkey = "praao:default:https://example.com/pay/1"
        old_browser = MagicMock()
        old_browser.close = AsyncMock()
        new_browser = MagicMock()
        new_browser.close = AsyncMock()

        old_entry = {"browser": old_browser, "pw": MagicMock(stop=AsyncMock())}
        new_entry = {"browser": new_browser, "pw": MagicMock(stop=AsyncMock())}
        state.active_payments[pkey] = new_entry

        await payment_manager.cleanup_payment_window(pkey, expected_entry=old_entry)
        self.assertIs(state.active_payments.get(pkey), new_entry)
        new_browser.close.assert_not_awaited()

    async def test_invalid_slug_and_account_id_return_400_not_500(self):
        with self.assertRaises(HTTPException) as ctx1:
            await shops_route.api_patch_shop_config("..\\web\\package", ShopConfigPatch(phone="0811111111"))
        self.assertEqual(ctx1.exception.status_code, 400)

        with self.assertRaises(HTTPException) as ctx2:
            await accounts_route.api_account_login_cancel("ratchhour", "../bad")
        self.assertEqual(ctx2.exception.status_code, 400)

        with self.assertRaises(HTTPException) as ctx3:
            await shops_route.api_praao_seatmap(target_date="2026-12-14", account_id="../bad")
        self.assertEqual(ctx3.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()
