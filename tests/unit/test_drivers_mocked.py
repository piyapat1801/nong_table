import asyncio
import logging
import unittest
from datetime import date
from unittest.mock import AsyncMock, MagicMock

from engine.booking import SiblingWonError
from engine.drivers.praao import PraaoDriver, sanitize_fulfill_headers
from engine.drivers.praao_hold import start_hold_heartbeat, stop_hold_heartbeat
from engine.drivers.praao_seats import rank_seat_candidates
from engine.drivers.ratchhour import RatchHourDriver
from engine.profile import Profile


def _praao_profile():
    return Profile(
        name="PRAAO",
        driver="praao",
        booking_url="https://praao-ratchayothin.com",
        trpc_url="https://praao-ratchayothin.com/api/trpc/table.createTableOrder?batch=1",
        timing={"open_hour": 0, "open_minute": 0, "advance_days": 6},
        viewport={"width": 430, "height": 932},
        user_agent="Mozilla/5.0",
        selectors={
            "session_ready": "p.font-medium",
            "proceed": "button",
            "name": "input[name=name]",
            "phone": "input[name=phone]",
            "plan_radio": "input[type=radio]",
            "submit_pay": "button.pay",
            "captcha_section": "section",
            "confirm": "button.confirm",
        },
        payload={"date_time_suffix": "T12:00:00.000Z"},
        defaults={"phone": "0812345678", "arrival_time": "20:30"},
        slug="praao",
        raw={"seat_rules": {"max_tables_weekday": 5, "max_tables_weekend": 3, "stage_center": [500, 380]}},
    )


def _ratch_profile():
    return Profile(
        name="Ratch Hour",
        driver="ratchhour",
        booking_url="https://ratchhour.com",
        trpc_url="https://ratchhour.com/api/trpc/table.createTableOrder?batch=1",
        timing={"open_hour": 12, "open_minute": 0, "advance_days": 7},
        viewport={"width": 430, "height": 932},
        user_agent="Mozilla/5.0",
        selectors={"name": "input[name=name]"},
        payload={"date_time_suffix": "T12:00:00.000Z"},
        defaults={"phone": "0812345678"},
        slug="ratchhour",
        raw={},
    )


class TestDriversMocked(unittest.IsolatedAsyncioTestCase):
    def test_praao_seat_override_capacity_dedup_and_null_fields(self):
        seats = [
            {"id": "s1", "name": "L1", "positionX": None, "positionY": None, "price": None, "groupId": None},
            {"id": "s2", "name": "RR1", "positionX": 500, "positionY": 400, "price": 500, "groupId": None},
            {"id": "s3", "name": "RR2", "positionX": 520, "positionY": 400, "price": 500, "groupId": None},
        ]
        groups = [
            {"id": "g1", "seats": [{"id": "s2", "groupOrder": None}, {"id": "s3", "groupOrder": 1}]},
        ]
        rules = {"max_tables_weekday": 5, "max_tables_weekend": 3, "preferred_groups": [["RR1", "RR2"]]}

        # Undersized override (L1 cap=4 for 8 guests): strict=True raises, strict=False falls back to RR1+RR2
        with self.assertRaises(RuntimeError):
            rank_seat_candidates(
                seats, set(), groups, person=8, target_date=date(2026, 12, 7),
                seat_rules=rules, seat_override=["L1"], strict_seats=True,
            )
        ranked = rank_seat_candidates(
            seats, set(), groups, person=8, target_date=date(2026, 12, 7),
            seat_rules=rules, seat_override=["L1"], strict_seats=False,
        )
        self.assertEqual(ranked[0]["names"], ["RR1", "RR2"])

        # Duplicate override names deduplicated cleanly
        ranked_dedup = rank_seat_candidates(
            seats, set(), groups, person=6, target_date=date(2026, 12, 7),
            seat_rules=rules, seat_override=["RR1", "rr1"], strict_seats=True,
        )
        self.assertEqual(ranked_dedup[0]["names"], ["RR1"])

    def test_sanitize_fulfill_headers_strips_compression_headers(self):
        cleaned = sanitize_fulfill_headers({
            "Content-Encoding": "br",
            "Content-Length": "123",
            "Transfer-Encoding": "chunked",
            "Content-Type": "application/json",
            "X-Custom": "ok",
        })
        low_keys = {k.lower() for k in cleaned}
        self.assertNotIn("content-encoding", low_keys)
        self.assertNotIn("content-length", low_keys)
        self.assertNotIn("transfer-encoding", low_keys)
        self.assertIn("x-custom", low_keys)

    async def test_hold_heartbeat_survives_transient_errors_and_stops_cleanly(self):
        attempts = 0

        async def flaky_post(url, **kwargs):
            nonlocal attempts
            attempts += 1
            if attempts <= 2:
                raise RuntimeError("transient nav hiccup")
            return MagicMock()

        page = MagicMock()
        page.is_closed.return_value = False
        page.context.request.post = AsyncMock(side_effect=flaky_post)

        task = start_hold_heartbeat(
            page,
            "hold_1",
            origin="https://praao-ratchayothin.com",
            interval_secs=0.02,
            max_consecutive_failures=5,
        )
        await asyncio.sleep(0.09)
        self.assertFalse(task.done(), "Heartbeat should survive 2 transient errors and keep running")
        self.assertGreaterEqual(attempts, 3)
        await stop_hold_heartbeat(task)
        self.assertTrue(task.done())

    async def test_praao_shoot_releases_hold_on_failure_and_respects_sibling_win(self):
        log = logging.getLogger("test.praao_drv")
        log.handlers.clear()
        log.addHandler(logging.NullHandler())
        drv = PraaoDriver(_praao_profile(), log)
        payload = drv.build_payload("Tester", 4, "0812345678", date(2026, 12, 14))
        drv._prewarm_candidates = [{"seat_ids": ["s1"], "names": ["RR1"], "capacity": 6, "tier": "test"}]
        drv._prewarm_plan = {"value": "plan_old", "label": "20:30"}
        drv._plans_from_fallback = True

        # 1) Already won sibling before holdSeats -> raises SiblingWonError immediately
        ev = asyncio.Event()
        ev.set()
        with self.assertRaises(SiblingWonError):
            await drv.shoot(MagicMock(), payload, False, cancel_retries_event=ev)

        # 2) Hold succeeds, checkout + handoff fail -> MUST call _release_hold(page, "hold_abc")
        released = []
        drv._sniper_hold_seats = AsyncMock(return_value={
            "ok": True,
            "holdId": "hold_abc",
            "expiresAt": "2026-12-14T00:05:00Z",
            "chosen": {"seatIds": ["s1"], "names": ["RR1"], "capacity": 6, "tier": "test"},
            "holdMs": 40,
            "cascadeAttempts": 1,
        })
        drv._fetch_plans_for_date = AsyncMock(return_value=[{"value": "plan_fresh", "time": "20:30", "label": "20:30"}])
        drv._open_checkout_with_hold = AsyncMock(side_effect=RuntimeError("checkout boom"))
        drv._visible_browser_handoff = AsyncMock(side_effect=RuntimeError("handoff cancelled"))
        drv._release_hold = AsyncMock(side_effect=lambda p, hid: released.append(hid))

        fake_page = MagicMock()
        fake_page.is_closed.return_value = True
        with self.assertRaises(RuntimeError):
            await drv.shoot(fake_page, payload, False)

        self.assertEqual(payload["0"]["json"]["tablePlan"], "plan_fresh", "Should refresh fallback plan after hold")
        self.assertEqual(released, ["hold_abc"], "Must release orphaned hold on failed checkout/handoff")

    async def test_ratchhour_fast_gate_open_uses_short_timeout_and_retries(self):
        log = logging.getLogger("test.ratch_drv")
        log.handlers.clear()
        log.addHandler(logging.NullHandler())
        drv = RatchHourDriver(_ratch_profile(), log)
        payload = drv.build_payload("Tester", 4, "0812345678", date(2026, 12, 14))

        seen_timeouts = []

        async def fake_prepare(page, pl, td, *, already_open=True, dry_run=False, gate_timeout_ms=None):
            seen_timeouts.append(gate_timeout_ms)
            if len(seen_timeouts) < 3:
                raise RuntimeError("Ratch Hour ปิดรับจองนอกเวลา (เปิดเฉพาะ 12:00–17:00 น.)")
            return True

        drv.prepare_form = fake_prepare
        ok = await drv._fast_gate_open_prepare(MagicMock(), payload, date(2026, 12, 14))
        self.assertTrue(ok)
        self.assertEqual(len(seen_timeouts), 3)
        self.assertTrue(all(t is not None and t <= 1200 for t in seen_timeouts))


if __name__ == "__main__":
    unittest.main()
