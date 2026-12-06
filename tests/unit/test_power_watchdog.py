import asyncio
import unittest
from datetime import datetime, timedelta

from engine.power import ES_CONTINUOUS, ES_SYSTEM_REQUIRED, KeepAwakeManager
from engine.profile import TZ_THAI
from engine.watchdog import SessionWatchdog


class _DummyProfile:
    name = "PRAAO"
    prewarm_secs = 90


class TestPowerAndWatchdog(unittest.IsolatedAsyncioTestCase):
    def test_keep_awake_ref_counting(self):
        calls = []
        mgr = KeepAwakeManager(set_state_fn=lambda flags: calls.append(flags) or True)

        self.assertFalse(mgr.active)
        mgr.acquire()
        self.assertTrue(mgr.active)
        self.assertEqual(calls, [ES_CONTINUOUS | ES_SYSTEM_REQUIRED])

        mgr.acquire()
        self.assertEqual(len(calls), 1, "Should not call OS API redundantly while active")

        mgr.release()
        self.assertTrue(mgr.active)
        self.assertEqual(len(calls), 1)

        mgr.release()
        self.assertFalse(mgr.active)
        self.assertEqual(calls[-1], ES_CONTINUOUS)

        mgr.sync_active_jobs(3)
        self.assertTrue(mgr.active)
        mgr.reset()
        self.assertFalse(mgr.active)

    async def test_watchdog_checkpoints_dedupe_and_telegram_alert(self):
        base_fire = datetime(2026, 12, 7, 0, 0, 0, tzinfo=TZ_THAI)
        current_time = [base_fire - timedelta(minutes=25)]  # Inside T-30m window
        mono_time = [1000.0]

        jobs = [
            {
                "id": "job_a",
                "shop": "praao",
                "account_id": "default",
                "account_label": "บัญชีหลัก",
                "target_date": "2026-12-14",
                "status": "countdown",
                "dry_run": False,
                "fire_at": base_fire.isoformat(),
            },
            {
                "id": "job_b",
                "shop": "praao",
                "account_id": "default",
                "account_label": "บัญชีหลัก",
                "target_date": "2026-12-14",
                "status": "countdown",
                "dry_run": False,
                "fire_at": base_fire.isoformat(),
            },
        ]

        check_calls = []
        session_updates = []
        job_warnings = []
        tg_alerts = []

        async def fake_check(prof, acc_id):
            check_calls.append((prof.name, acc_id))
            return False

        async def fake_notify(**kwargs):
            tg_alerts.append(kwargs)
            return {"ok": True}

        wd = SessionWatchdog(
            get_jobs_fn=lambda: jobs,
            on_session_checked=lambda s, a, v, t: session_updates.append((s, a, v)),
            on_job_warning=lambda j, w, m, l: job_warnings.append((j["id"], w, l)),
            check_session_fn=fake_check,
            notify_expired_fn=fake_notify,
            load_profile_fn=lambda slug: _DummyProfile(),
            now_fn=lambda: current_time[0],
            monotonic_fn=lambda: mono_time[0],
        )

        # Tick 1 at T-25m: both jobs hit T-30m, but check_session & Telegram deduped to 1!
        r1 = await wd.tick()
        self.assertEqual(len(r1), 2)
        self.assertEqual(len(check_calls), 1, "Second job should reuse recent check cache")
        self.assertTrue(r1[1]["reused"])
        self.assertEqual(len(tg_alerts), 1, "Telegram alert should be deduped per (shop, account, fire_at, cp)")
        self.assertEqual(len(job_warnings), 2)
        self.assertTrue(all(w[1] is not None for w in job_warnings))
        # Jobs must NOT be cancelled
        self.assertTrue(all(j["status"] == "countdown" for j in jobs))

        # Tick 2 right after: nothing re-runs
        r2 = await wd.tick()
        self.assertEqual(len(r2), 0)

        # Advance to T-8m and +10 minutes monotonic (cache expired) -> hits T-10m
        current_time[0] = base_fire - timedelta(minutes=8)
        mono_time[0] += 600.0
        r3 = await wd.tick()
        self.assertEqual(len(r3), 2)
        self.assertEqual(r3[0]["checkpoint"], "T-10m")
        self.assertEqual(len(check_calls), 2)
        self.assertEqual(len(tg_alerts), 2)


if __name__ == "__main__":
    unittest.main()
