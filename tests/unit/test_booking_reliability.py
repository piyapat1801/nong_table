import asyncio
import json
import logging
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from engine import booking, logger as eng_logger
from engine.power import ES_CONTINUOUS, ES_SYSTEM_REQUIRED, KeepAwakeManager
from engine.profile import Profile, TZ_THAI
from engine.timesync import ClockSync
from engine.watchdog import SessionWatchdog


def _make_profile(max_retries=3):
    return Profile(
        name="TestShop",
        driver="ratchhour",
        booking_url="https://example.com/book",
        trpc_url="https://example.com/api/trpc",
        timing={"open_hour": 0, "open_minute": 0, "advance_days": 7, "prewarm_secs": 90},
        viewport={"width": 400, "height": 800},
        user_agent="Mozilla/5.0",
        selectors={"name": "input[name=name]"},
        payload={},
        defaults={"phone": "0812345678"},
        parallel_shots=1,
        max_retries=max_retries,
        slug="testshop",
        raw={},
    )


class _DummyDriver:
    def __init__(self, *, fail_times=0, win_id="ord_999"):
        self.fail_times = fail_times
        self.win_id = win_id
        self.shoot_calls = 0

    def build_payload(self, name, person, phone, target_date, note=None, **opts):
        return {"0": {"json": {"name": name, "person": person, "contactPhone": phone, "tablePlan": "plan_1"}}}

    async def prepare_form(self, page, payload, target_date, already_open=True, dry_run=False):
        return True

    async def shoot(self, page, payload, pre_clicked, parallel=1, clock=None, burst_offsets_ms=None, already_open=True, cancel_retries_event=None):
        self.shoot_calls += 1
        if self.shoot_calls <= self.fail_times:
            raise RuntimeError("temporary fail")
        return {"winner": {"result": {"data": {"json": {"id": self.win_id, "price": 500}}}}}

    def parse_result(self, resp):
        return resp["winner"]["result"]["data"]["json"]


class _FakePlaywrightCM:
    def __init__(self):
        self.browser = MagicMock()
        self.ctx = MagicMock()
        self.page = MagicMock()
        self.page.route = AsyncMock()
        self.ctx.new_page = AsyncMock(return_value=self.page)
        self.ctx.request = MagicMock()
        self.browser.new_context = AsyncMock(return_value=self.ctx)
        self.browser.close = AsyncMock()
        self.pw = MagicMock()
        self.pw.chromium.launch = AsyncMock(return_value=self.browser)

    async def __aenter__(self):
        return self.pw

    async def __aexit__(self, *args):
        return False


class TestBookingReliability(unittest.IsolatedAsyncioTestCase):
    def test_keep_awake_no_split_brain_and_checks_os_return(self):
        calls = []
        mgr = KeepAwakeManager(set_state_fn=lambda f: calls.append(f) or True)

        # Server has 2 active jobs; CLI/countdown acquires & releases -> must STAY active!
        mgr.sync_active_jobs(2)
        self.assertTrue(mgr.active)
        mgr.acquire()
        mgr.release()
        self.assertTrue(mgr.active)
        self.assertEqual(calls, [ES_CONTINUOUS | ES_SYSTEM_REQUIRED])

        mgr.sync_active_jobs(0)
        self.assertFalse(mgr.active)
        self.assertEqual(calls[-1], ES_CONTINUOUS)

        # If OS call returns False (e.g. non-Windows), active must stay False
        mgr_fail = KeepAwakeManager(set_state_fn=lambda f: False)
        mgr_fail.acquire()
        self.assertFalse(mgr_fail.active)

    def test_resync_accept_guard_rejects_degraded_fallback(self):
        good_edge = ClockSync(offset=-1.85, rtt_ms=40, min_rtt_ms=35, uncertainty_ms=18, edges=2, source="page-edge")
        bad_fallback = ClockSync(offset=0.1, rtt_ms=300, min_rtt_ms=250, uncertainty_ms=350, edges=0, source="fallback")
        bad_none = ClockSync(offset=0.0, rtt_ms=80, min_rtt_ms=80, uncertainty_ms=500, edges=0, source="none")
        good_new = ClockSync(offset=-1.84, rtt_ms=42, min_rtt_ms=38, uncertainty_ms=20, edges=1, source="page-edge")

        self.assertFalse(booking._should_accept_resync(good_edge, bad_fallback))
        self.assertFalse(booking._should_accept_resync(good_edge, bad_none))
        self.assertTrue(booking._should_accept_resync(good_edge, good_new))
        self.assertTrue(booking._should_accept_resync(bad_none, bad_fallback))

    async def test_history_write_failure_does_not_retry_duplicate_booking(self):
        prof = _make_profile(max_retries=3)
        drv = _DummyDriver(win_id="ord_single")
        log = logging.getLogger("test.no_dupe")
        log.handlers.clear()
        log.addHandler(logging.NullHandler())

        win_signals = []
        done_events = []
        fake_clock = ClockSync(offset=0.0, rtt_ms=20, min_rtt_ms=20, uncertainty_ms=10, edges=2, source="page-edge")

        with tempfile.TemporaryDirectory() as td:
            sess = Path(td) / "default.json"
            sess.write_text("{}", encoding="utf-8")
            with patch.object(booking, "async_playwright", return_value=_FakePlaywrightCM()), \
                 patch.object(booking, "get_session_file", return_value=sess), \
                 patch.object(booking, "measure_clock", AsyncMock(return_value=fake_clock)), \
                 patch.object(booking, "save_booking_history", side_effect=PermissionError("WinError 5")):
                out = await booking.run(
                    prof, drv, log,
                    name="Tester", person=4, phone="0812345678",
                    target_date=date.today(),  # already_open=True
                    on_event=lambda ev, d: done_events.append((ev, d)) if ev == "done" else None,
                    on_win_signal=lambda: win_signals.append("won") or "stopped",
                    manage_keep_awake=False,
                    defer_telegram=True,
                )

        self.assertEqual(drv.shoot_calls, 1, "Must NEVER re-shoot after booking succeeded!")
        self.assertEqual(out["order_id"], "ord_single")
        self.assertEqual(out["url"], "https://example.com/book/purchase/ord_single")
        self.assertEqual(win_signals, ["won"])
        self.assertEqual(len(done_events), 1)

    async def test_race_mode_cancel_before_attempt_1_and_after_final_failure(self):
        prof = _make_profile(max_retries=2)
        log = logging.getLogger("test.race")
        log.handlers.clear()
        log.addHandler(logging.NullHandler())
        fake_clock = ClockSync(offset=0.0, rtt_ms=20, min_rtt_ms=20, uncertainty_ms=10, edges=2, source="page-edge")

        # Case 1: Sibling already won before prewarm/attempt 1 -> 0 shoots
        ev1 = asyncio.Event()
        ev1.set()
        drv1 = _DummyDriver()
        with self.assertRaises(booking.SiblingWonError):
            await booking.run(
                prof, drv1, log,
                name="B", person=4, phone="0812345678",
                target_date=date.today(),
                cancel_retries_event=ev1,
                manage_keep_awake=False,
                defer_telegram=True,
            )
        self.assertEqual(drv1.shoot_calls, 0)

        # Case 2: Sibling wins DURING final failing attempt -> raises SiblingWonError (not RuntimeError!)
        ev2 = asyncio.Event()

        class _SetOnFailDriver(_DummyDriver):
            async def shoot(self, *args, **kwargs):
                self.shoot_calls += 1
                if self.shoot_calls == 2:
                    ev2.set()
                raise RuntimeError("conflict")

        drv2 = _SetOnFailDriver()
        with tempfile.TemporaryDirectory() as td:
            sess = Path(td) / "default.json"
            sess.write_text("{}", encoding="utf-8")
            with patch.object(booking, "async_playwright", return_value=_FakePlaywrightCM()), \
                 patch.object(booking, "get_session_file", return_value=sess), \
                 patch.object(booking, "measure_clock", AsyncMock(return_value=fake_clock)):
                with self.assertRaises(booking.SiblingWonError):
                    await booking.run(
                        prof, drv2, log,
                        name="B", person=4, phone="0812345678",
                        target_date=date.today(),
                        cancel_retries_event=ev2,
                        manage_keep_awake=False,
                        defer_telegram=True,
                    )

    def test_save_booking_history_persists_constructed_fallback_url(self):
        with tempfile.TemporaryDirectory() as td:
            hfile = Path(td) / "history.json"
            orig = os.environ.get("TABLEDECK_HISTORY_FILE")
            os.environ["TABLEDECK_HISTORY_FILE"] = str(hfile)
            try:
                log = logging.getLogger("test.hist_url")
                log.handlers.clear()
                log.addHandler(logging.NullHandler())
                booking.save_booking_history(
                    {"id": "ord_77", "price": 500},
                    {"0": {"json": {"tablePlan": "p1"}}},
                    log,
                    shop="ratchhour",
                    name="Test",
                    person=4,
                    target_date=date(2026, 12, 20),
                    payment_url="https://ratchhour.com/purchase/ord_77",
                )
                saved = json.loads(hfile.read_text(encoding="utf-8"))
                self.assertEqual(saved[0]["url"], "https://ratchhour.com/purchase/ord_77")
            finally:
                if orig is None:
                    os.environ.pop("TABLEDECK_HISTORY_FILE", None)
                else:
                    os.environ["TABLEDECK_HISTORY_FILE"] = orig

    async def test_watchdog_edit_recheck_cache_invalidation_and_transient_error(self):
        fire1 = datetime(2026, 12, 7, 0, 0, 0, tzinfo=TZ_THAI)
        fire2 = datetime(2026, 12, 8, 0, 0, 0, tzinfo=TZ_THAI)
        now_box = [fire1 - timedelta(minutes=25)]
        mono_box = [1000.0]

        jobs = [
            {
                "id": "job_bad_shop",
                "shop": "deleted_shop",
                "account_id": "default",
                "status": "countdown",
                "dry_run": False,
                "fire_at": fire1.isoformat(),
            },
            {
                "id": "job_good",
                "shop": "praao",
                "account_id": "default",
                "account_label": "บัญชีหลัก",
                "target_date": "2026-12-14",
                "status": "countdown",
                "dry_run": False,
                "fire_at": fire1.isoformat(),
            },
        ]

        check_outcomes = [None, False, True]  # 1st transient None, 2nd expired, 3rd valid after re-login
        tg_calls = []

        async def fake_check(prof, acc):
            return check_outcomes.pop(0)

        async def fake_notify(**kw):
            tg_calls.append(kw)
            return {"ok": True}

        def fake_load_profile(slug):
            if slug == "deleted_shop":
                raise FileNotFoundError("gone")
            return _make_profile()

        wd = SessionWatchdog(
            get_jobs_fn=lambda: jobs,
            on_session_checked=lambda *a: None,
            on_job_warning=lambda *a: None,
            check_session_fn=fake_check,
            notify_expired_fn=fake_notify,
            load_profile_fn=fake_load_profile,
            now_fn=lambda: now_box[0],
            monotonic_fn=lambda: mono_box[0],
        )

        # Tick 1: job_bad_shop doesn't crash sweep; job_good gets transient None -> no false alert, not marked done
        r1 = await wd.tick()
        self.assertEqual(r1, [])
        self.assertEqual(tg_calls, [])

        # Tick 2: retries T-30m, gets False -> alerts once
        r2 = await wd.tick()
        self.assertEqual(len(r2), 1)
        self.assertFalse(r2[0]["valid"])
        self.assertEqual(len(tg_calls), 1)

        # Simulate user re-login (invalidate cache) + editing job_good to fire2 (new target_date!)
        wd.invalidate_cache("praao", "default")
        jobs[1]["fire_at"] = fire2.isoformat()
        now_box[0] = fire2 - timedelta(minutes=25)

        # Tick 3: MUST re-check edited job and get fresh True (not skipped, not stale False!)
        r3 = await wd.tick()
        self.assertEqual(len(r3), 1)
        self.assertTrue(r3[0]["valid"])
        self.assertFalse(r3[0]["reused"])

    def test_logger_reuses_shared_file_handler_no_leak(self):
        l1 = eng_logger.get_logger("shop_a")
        l2 = eng_logger.get_logger("shop_a")
        fhs1 = [h for h in l1.handlers if isinstance(h, logging.FileHandler)]
        fhs2 = [h for h in l2.handlers if isinstance(h, logging.FileHandler)]
        self.assertEqual(len(fhs1), 1)
        self.assertIs(fhs1[0], fhs2[0])


if __name__ == "__main__":
    unittest.main()
