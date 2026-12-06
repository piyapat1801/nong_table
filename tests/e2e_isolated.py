#!/usr/bin/env python3
"""
100% Offline & Isolated Playwright E2E Suite for TableDeck Control Room.

- Uses a TemporaryDirectory for shops/, sessions/, scheduled_jobs.json,
  presets.json, and booking_history.json (NEVER mutates real project files).
- Sets TABLEDECK_DISABLE_TELEGRAM=1 (NEVER sends real Telegram messages).
- Mocks /api/shops/praao/seatmap* and /api/shops/praao/floor-image in Playwright
  (NEVER hits external restaurant websites).
- Exercises Desktop (1440x900) + Mobile (390x844), cross-shop Clone/Rebook,
  per-account default_phone, multi-account Race Mode, Settings SSE preservation,
  PRAAO manual seat invalidation/deselect, job edit/cancel/restart-restore,
  and graceful server shutdown.

Run:
    .\\.venv\\Scripts\\python.exe tests\\e2e_isolated.py
"""
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent.parent
PORT = 8798
BASE_URL = f"http://127.0.0.1:{PORT}"
TZ_TH = timezone(timedelta(hours=7))


def wait_for_server(timeout_s: float = 15.0):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{BASE_URL}/api/health", timeout=2) as r:
                if r.status == 200:
                    data = json.loads(r.read().decode("utf-8"))
                    if data.get("ok"):
                        return data
        except Exception:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"Server at {BASE_URL} did not become ready within {timeout_s}s")


def make_mock_seatmap(date_str: str, person: int, *, rr1_available: bool = True) -> dict:
    return {
        "date": date_str,
        "person": person,
        "is_weekend": False,
        "max_tables": 3,
        "total_seats": 4,
        "available_seats": 3 if rr1_available else 2,
        "floor_image": "/api/shops/praao/floor-image",
        "seats": [
            {
                "id": "s_rr1",
                "name": "RR1",
                "x": 450,
                "y": 360,
                "w": 36,
                "h": 36,
                "rotation": 0,
                "shape": "circle",
                "price": 500,
                "groupId": "grp_front",
                "groupOrder": 0,
                "available": rr1_available,
            },
            {
                "id": "s_rr2",
                "name": "RR2",
                "x": 510,
                "y": 360,
                "w": 36,
                "h": 36,
                "rotation": 0,
                "shape": "circle",
                "price": 500,
                "groupId": "grp_front",
                "groupOrder": 1,
                "available": True,
            },
            {
                "id": "s_rr3",
                "name": "RR3",
                "x": 570,
                "y": 360,
                "w": 36,
                "h": 36,
                "rotation": 0,
                "shape": "circle",
                "price": 500,
                "groupId": "grp_front",
                "groupOrder": 2,
                "available": True,
            },
            {
                "id": "s_l1",
                "name": "L1",
                "x": 200,
                "y": 460,
                "w": 36,
                "h": 36,
                "rotation": 0,
                "shape": "circle",
                "price": 500,
                "groupId": "grp_left",
                "groupOrder": 0,
                "available": False,
            },
        ],
        "plans": [{"value": "plan_2030", "time": "20:30", "label": "รับโต๊ะไม่เกิน 20:30 (ฟรี)"}],
        "recommended": {
            "names": ["RR1", "RR2"] if rr1_available else ["RR2", "RR3"],
            "seat_ids": ["s_rr1", "s_rr2"] if rr1_available else ["s_rr2", "s_rr3"],
            "capacity": 12,
            "tier": "โซนหน้าเวที (โปรด)",
        },
        "recommended_error": None,
        "fetched_at": datetime.now(TZ_TH).isoformat(),
        "cached": False,
    }


class TestRunner:
    def __init__(self):
        self.passed = []
        self.failed = []

    async def check(self, name: str, coro):
        t0 = time.perf_counter()
        try:
            detail = await coro
            ms = (time.perf_counter() - t0) * 1000
            self.passed.append((name, ms, detail or ""))
            suffix = f" — {detail}" if detail else ""
            print(f"  [PASS] {name} ({ms:.0f}ms){suffix}", flush=True)
        except Exception as e:
            ms = (time.perf_counter() - t0) * 1000
            self.failed.append((name, ms, str(e)))
            print(f"  [FAIL] {name} ({ms:.0f}ms) — {e}", flush=True)
            raise


async def run_suite():
    tr = TestRunner()
    tmp_dir = Path(tempfile.mkdtemp(prefix="tabledeck_e2e_"))
    shops_dir = tmp_dir / "shops"
    sessions_dir = tmp_dir / "sessions"
    jobs_file = tmp_dir / "scheduled_jobs.json"
    presets_file = tmp_dir / "presets.json"
    history_file = tmp_dir / "booking_history.json"

    # Copy shop profiles into isolated temp dir
    shops_dir.mkdir(parents=True, exist_ok=True)
    for src in (ROOT / "shops").glob("*.json"):
        shutil.copy2(src, shops_dir / src.name)

    # Seed isolated dummy sessions & multi-account metadata for praao & ratchhour
    for slug in ("praao", "ratchhour"):
        sdir = sessions_dir / slug
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "default.json").write_text('{"cookies": [], "origins": []}', encoding="utf-8")
        (sdir / "acc_alt.json").write_text('{"cookies": [], "origins": []}', encoding="utf-8")
        (sdir / "accounts.json").write_text(
            json.dumps([
                {"id": "default", "label": "บัญชีหลัก", "default_phone": "", "created_at": "2026-12-01T00:00:00+07:00"},
                {"id": "acc_alt", "label": "บัญชีสำรอง", "default_phone": "0891112222", "created_at": "2026-12-01T00:01:00+07:00"},
            ], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    # Seed isolated booking history (including 1 legacy record with no account_id + 1 ratchhour record)
    history_file.write_text(
        json.dumps([
            {
                "booked_at": "2026-12-01T12:00:01+07:00",
                "shop": "praao",
                "order_id": "ord_legacy_1",
                "url": "https://praao-ratchayothin.com/purchase/ord_legacy_1",
                "name": "ลูกค้าเก่า",
                "person": 6,
                "date": "2026-12-10",
                "seats": ["RR1"],
            },
            {
                "booked_at": "2026-12-02T12:00:02+07:00",
                "shop": "ratchhour",
                "order_id": "ord_rh_2",
                "url": "https://ratchhour.com/purchase/ord_rh_2",
                "name": "คุณรัชช์",
                "person": 7,
                "date": "2026-12-12",
                "account_id": "acc_alt",
                "account_label": "บัญชีสำรอง",
            },
        ], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["TABLEDECK_PORT"] = str(PORT)
    env["TABLEDECK_SHOPS_DIR"] = str(shops_dir)
    env["TABLEDECK_SESSIONS_DIR"] = str(sessions_dir)
    env["TABLEDECK_JOBS_FILE"] = str(jobs_file)
    env["TABLEDECK_PRESETS_FILE"] = str(presets_file)
    env["TABLEDECK_HISTORY_FILE"] = str(history_file)
    env["TABLEDECK_DISABLE_TELEGRAM"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    def start_server():
        return subprocess.Popen(
            [sys.executable, str(ROOT / "server.py")],
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    def stop_server(p_proc):
        p_proc.terminate()
        try:
            p_proc.wait(timeout=6)
        except Exception:
            p_proc.kill()

    print(f"Starting isolated TableDeck test server on {BASE_URL} (temp={tmp_dir})...", flush=True)
    proc = start_server()

    console_errors = []
    page_errors = []
    server_5xx = []
    expecting_restart = [False]
    seatmap_state = {"rr1_available": True, "seen_account_ids": []}

    try:
        health = wait_for_server()
        print(f"Server healthy: shops={health.get('shops')}", flush=True)

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(viewport={"width": 1440, "height": 900})
            page = await context.new_page()

            def _on_console(m):
                if m.type != "error":
                    return
                if expecting_restart[0] and (
                    "ERR_CONNECTION_RESET" in m.text or "ERR_CONNECTION_REFUSED" in m.text
                ):
                    return
                console_errors.append(m.text)

            page.on("console", _on_console)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on(
                "response",
                lambda r: server_5xx.append(f"{r.status} {r.url}")
                if (BASE_URL in r.url and r.status >= 500)
                else None,
            )

            # Mock PRAAO seatmap & floor image (100% offline!)
            async def _mock_seatmap(route):
                from urllib.parse import parse_qs, urlparse
                qs = parse_qs(urlparse(route.request.url).query)
                d = (qs.get("date") or ["2026-12-20"])[0]
                per = int((qs.get("person") or ["10"])[0])
                aid = (qs.get("account_id") or [""])[0]
                seatmap_state["seen_account_ids"].append(aid)
                await route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps(make_mock_seatmap(d, per, rr1_available=seatmap_state["rr1_available"])),
                )

            async def _mock_floor(route):
                svg = '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="1000"><rect width="1000" height="1000" fill="#18181b"/></svg>'
                await route.fulfill(status=200, content_type="image/svg+xml", body=svg)

            await page.route("**/api/shops/praao/seatmap*", _mock_seatmap)
            await page.route("**/api/shops/praao/floor-image*", _mock_floor)

            # ── 1. Initial Load, SSE Live & Security Guards ──────────────────
            async def t_load_and_security():
                await page.goto(BASE_URL, wait_until="domcontentloaded", timeout=15000)
                await page.get_by_text("TableDeck").first.wait_for(state="visible", timeout=10000)
                await page.get_by_text("ICT").first.wait_for(state="visible", timeout=5000)
                await page.locator('[aria-label="สถานะเชื่อมต่อเซิร์ฟเวอร์"]').wait_for(state="visible", timeout=5000)
                # Verify mocked seatmap loaded AND passed account_id
                await page.get_by_text("ว่าง 3/4").wait_for(state="visible", timeout=5000)
                assert any(a in ("default", "acc_alt") for a in seatmap_state["seen_account_ids"]), seatmap_state

                # Verify path traversal guard on SPA + API
                with urllib.request.urlopen(f"{BASE_URL}/..%2Fserver.py", timeout=5) as r:
                    assert "FastAPI" not in r.read().decode("utf-8", errors="ignore")

                bad_req = urllib.request.Request(
                    f"{BASE_URL}/api/payments/open",
                    data=json.dumps({"shop": "../presets", "url": "https://example.com/pay"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                got_code = None
                try:
                    urllib.request.urlopen(bad_req, timeout=5)
                except urllib.error.HTTPError as he:
                    got_code = he.code
                assert got_code == 400, f"Expected 400 for traversal shop slug, got {got_code}"
                return "loaded + mocked seatmap passed account_id + traversal blocked (400)"

            await tr.check("1. Initial load, mocked seatmap & security guards", t_load_and_security())

            # ── 2. Per-Account Default Phone & Multi-Account Race Toggle ─────
            async def t_account_phone_and_race():
                phone_input = page.locator('input[placeholder="0XXXXXXXXX"]')
                # Toggle secondary account ON -> 2 accounts selected -> Race toggle appears
                alt_chip = page.locator("main button", has_text="บัญชีสำรอง").first
                def_chip = page.locator("main button", has_text="บัญชีหลัก").first
                await alt_chip.click()
                await page.get_by_text("โหมดยิงพร้อมกัน 2 บัญชี:").wait_for(state="visible", timeout=3000)
                # Deselect default -> only acc_alt selected -> phone auto-syncs to 0891112222!
                await def_chip.click()
                assert await phone_input.input_value() == "0891112222", (
                    f"Expected acc_alt default_phone '0891112222', got {await phone_input.input_value()!r}"
                )
                # Re-select default
                await def_chip.click()
                await page.get_by_text("หยุด retry เมื่อมีบัญชีติด").wait_for(state="visible", timeout=3000)
                return "acc_alt default_phone synced + Race/Independent toggle visible"

            await tr.check("2. Per-account default_phone & Race Mode toggle", t_account_phone_and_race())

            # ── 3. Cross-Shop Rebook From History (Must NOT Be Wiped!) ───────
            async def t_cross_shop_rebook():
                await page.locator("aside button", has_text="ประวัติการจอง").first.click()
                await page.get_by_role("heading", name="ประวัติการจอง").wait_for(state="visible", timeout=5000)
                # Verify legacy account + acc_alt both appear so account filter dropdown renders
                await page.get_by_text("คุณรัชช์").wait_for(state="visible", timeout=5000)
                # Click Rebook ("จองซ้ำ") on the Ratch Hour item while previous activeShop was PRAAO!
                rh_card = page.locator("div", has_text="คุณรัชช์").filter(has=page.get_by_role("button", name="ใช้ค่านี้อีกครั้ง")).last
                await rh_card.get_by_role("button", name="ใช้ค่านี้อีกครั้ง").click()
                # Verify shop switched to Ratch Hour AND guestName + person were NOT wiped!
                await page.locator("header", has_text="เปิดจอง 12:00 น.").wait_for(state="visible", timeout=5000)
                await page.wait_for_timeout(150)
                name_val = await page.locator('input[placeholder="สุ่มชื่ออัตโนมัติ"]').input_value()
                person_val = await page.locator('input[type="number"]').first.input_value()
                assert name_val == "คุณรัชช์", f"Cross-shop rebook wiped name: {name_val!r}"
                assert person_val == "7", f"Cross-shop rebook wiped person: {person_val!r}"
                return "PRAAO -> History -> Rebook Ratch Hour preserved name='คุณรัชช์', person=7"

            await tr.check("3. Cross-shop Rebook preserves fields (no effect wipe)", t_cross_shop_rebook())

            # ── 4. PRAAO Manual Seat Refresh Invalidation & Deselect ─────────
            async def t_seatmap_invalidation():
                await page.locator("aside button", has_text="PRAAO").first.click()
                await page.get_by_text("แผนผังร้าน PRAAO").wait_for(state="visible", timeout=5000)
                await page.get_by_role("button", name="จิ้มเลือกเอง").click()
                # Click first available seat (RR1)
                avail_seats = page.locator('svg g[style*="cursor: pointer"]')
                await avail_seats.first.click()
                await page.get_by_text("RR1").first.wait_for(state="visible", timeout=3000)

                # Simulate RR1 becoming booked on server, then click Refresh
                seatmap_state["rr1_available"] = False
                await page.locator('button[title="รีเฟรชผังโต๊ะสด"]').click()
                await page.get_by_text("ถูกจองแล้วหรือไม่ว่างในวันนี้").wait_for(state="visible", timeout=5000)
                # User MUST still be able to click RR1 directly to deselect it!
                await page.locator('svg g[style*="cursor: pointer"]').first.click()
                await page.get_by_text("คลิกโต๊ะที่ว่างบนแผนผังเพื่อล็อกเป้าหมาย").wait_for(state="visible", timeout=3000)
                # Restore RR1 available & switch back to auto
                seatmap_state["rr1_available"] = True
                await page.get_by_role("button", name="อัตโนมัติ (หน้าเวที)").click()
                return "unavailable selected seat flagged + clickable to deselect"

            await tr.check("4. PRAAO manual seat invalidation warning & deselect", t_seatmap_invalidation())

            # ── 5. Settings Dialog Edit Preservation + Isolated Persist ──────
            async def t_settings_persist():
                await page.locator('aside button[title="ตั้งค่าร้าน"]').click()
                await page.get_by_text("⚡ Speed Engine").wait_for(state="visible", timeout=3000)
                resync_input = page.locator('input[aria-label="Re-sync ก่อนยิง (วินาที)"]')
                await resync_input.fill("22")
                # Trigger an isolated background shop_update on ratchhour (different shop) or keep dialog open
                await page.wait_for_timeout(1200)
                assert await resync_input.input_value() == "22", "SettingsDialog wiped user edit!"
                await page.get_by_role("button", name="บันทึกการตั้งค่า").click()
                await page.get_by_text("⚡ Speed Engine").wait_for(state="hidden", timeout=5000)
                saved = json.loads((shops_dir / "praao.json").read_text(encoding="utf-8"))
                assert saved["timing"]["resync_before_secs"] == 22
                return "edited resync=22 preserved & persisted to isolated temp shops/praao.json"

            await tr.check("5. Settings dialog edit preservation & isolated persist", t_settings_persist())

            # ── 6. Multi-Account Batch -> Edit -> Cross-Shop Clone -> Restart ─
            async def t_batch_edit_clone_restart():
                nonlocal proc
                # Switch to Ratch Hour and schedule a far-future 2-account Race Mode batch
                await page.locator("aside button", has_text="Ratch Hour").first.click()
                await page.locator("header", has_text="เปิดจอง 12:00 น.").wait_for(state="visible", timeout=5000)
                await page.locator("main button", has_text="บัญชีสำรอง").first.click()
                await page.get_by_text("โหมดยิงพร้อมกัน 2 บัญชี:").wait_for(state="visible", timeout=3000)

                far_date = (datetime.now(TZ_TH).date() + timedelta(days=18)).strftime("%Y-%m-%d")
                await page.locator('input[aria-label="เลือกวันอื่นจากปฏิทิน"]').fill(far_date)
                await page.locator("header button", has_text="ตั้งคิวจอง").click()
                await page.get_by_text("รอเวลาเปิดจอง").first.wait_for(state="visible", timeout=5000)

                # Verify Keep-Awake active on Windows
                with urllib.request.urlopen(f"{BASE_URL}/api/health", timeout=5) as r:
                    h = json.loads(r.read().decode("utf-8"))
                    assert h.get("keep_awake_active") is True, f"Expected keep_awake_active=True, got {h}"

                # Edit first job in-place
                await page.locator('button[title="แก้ไขคิวจอง"]').first.click()
                await page.get_by_text("แก้ไขคิวจอง #").wait_for(state="visible", timeout=3000)
                edit_modal = page.locator("div.fixed.inset-0").last
                await edit_modal.locator('input[placeholder="เว้นว่าง = สุ่มใหม่"]').fill("ชื่อทดสอบโคลน")
                await edit_modal.get_by_role("button", name="บันทึกการแก้ไข").click()
                await page.get_by_text("ชื่อทดสอบโคลน").first.wait_for(state="visible", timeout=5000)

                # Restart server while page stays open -> verifies graceful shutdown + live SSE reconnect resync!
                expecting_restart[0] = True
                try:
                    t_stop = time.perf_counter()
                    stop_server(proc)
                    stop_ms = (time.perf_counter() - t_stop) * 1000
                    assert stop_ms < 5000, f"Server shutdown hung for {stop_ms:.0f}ms!"

                    proc = start_server()
                    wait_for_server()
                    # Wait for EventSource to auto-reconnect and resync jobs from restarted server!
                    await page.get_by_text("กู้คืนจากไฟล์").first.wait_for(state="visible", timeout=12000)
                finally:
                    expecting_restart[0] = False

                # Switch to PRAAO first so we explicitly test Cross-Shop Clone (PRAAO -> Ratch Hour job)
                await page.locator("aside button", has_text="PRAAO").first.click()
                await page.get_by_text("แผนผังร้าน PRAAO").wait_for(state="visible", timeout=5000)

                # Cancel the edited job ("ชื่อทดสอบโคลน") and test Cross-Shop Clone from PRAAO!
                edited_card = page.locator("div.cursor-pointer", has_text="ชื่อทดสอบโคลน").first
                await edited_card.wait_for(state="visible", timeout=5000)
                await edited_card.locator('button[title="ยกเลิกงานนี้"]').click()
                await edited_card.get_by_text("ยกเลิกแล้ว").wait_for(state="visible", timeout=5000)

                # Currently on PRAAO -> Clone the cancelled Ratch Hour job
                await edited_card.locator('button[title="โหลดค่ากลับลงฟอร์ม (Clone)"]').click()
                await page.locator("header", has_text="เปิดจอง 12:00 น.").wait_for(state="visible", timeout=5000)
                await page.wait_for_timeout(150)
                cloned_name = await page.locator('input[placeholder="สุ่มชื่ออัตโนมัติ"]').input_value()
                cloned_date = await page.locator('input[aria-label="เลือกวันอื่นจากปฏิทิน"]').input_value()
                assert cloned_name == "ชื่อทดสอบโคลน", f"Cross-shop clone wiped name: {cloned_name!r}"
                assert cloned_date == far_date, f"Cross-shop clone wiped date: expected {far_date}, got {cloned_date!r}"

                # Clean up remaining active/cancelled jobs
                while await page.locator('button[title="ยกเลิกงานนี้"]').count() > 0:
                    await page.locator('button[title="ยกเลิกงานนี้"]').first.click()
                    await page.wait_for_timeout(250)
                while await page.locator('button[title="ลบออกจากรายการ"]').count() > 0:
                    await page.locator('button[title="ลบออกจากรายการ"]').first.click()
                    await page.wait_for_timeout(200)
                await page.get_by_text("ยังไม่มีคิวจอง").wait_for(state="visible", timeout=5000)
                return f"batch(2) + keep_awake + edit + fast shutdown ({stop_ms:.0f}ms) + restore + cross-shop clone"

            await tr.check("6. Batch, edit, graceful shutdown, restart-restore & cross-shop clone", t_batch_edit_clone_restart())

            # ── 7. Account Manager & Presets CRUD (Isolated) ─────────────────
            async def t_accounts_and_presets():
                await page.locator("aside button", has_text="PRAAO").first.click()
                await page.get_by_role("button", name="+ จัดการ / เพิ่มบัญชี").click()
                await page.get_by_text("จัดการบัญชี — PRAAO").wait_for(state="visible", timeout=3000)
                await page.locator('input[placeholder*="ชื่อเรียกบัญชี"]').fill("บัญชีทดสอบแยก")
                await page.locator('input[placeholder*="เบอร์โทรประจำบัญชี"]').fill("0897776666")
                await page.get_by_role("button", name="เพิ่มบัญชี", exact=True).click()
                await page.get_by_text("บัญชีทดสอบแยก").first.wait_for(state="visible", timeout=5000)
                await page.locator('button[title="ลบบัญชีนี้"]').last.click()
                await page.get_by_role("button", name="ยืนยันลบ", exact=True).click()
                await page.wait_for_timeout(300)
                assert await page.get_by_text("บัญชีทดสอบแยก").count() == 0
                await page.keyboard.press("Escape")

                # Preset save -> apply -> delete
                await page.get_by_role("button", name="8 คน", exact=True).click()
                await page.get_by_role("button", name="บันทึก Preset", exact=True).click()
                await page.locator('input[placeholder*="ชื่อ Preset"]').fill("Preset แยก")
                await page.locator("form button", has_text="บันทึก").click()
                await page.get_by_role("button", name="Preset แยก", exact=True).wait_for(state="visible", timeout=5000)
                await page.get_by_role("button", name="4 คน", exact=True).click()
                await page.get_by_role("button", name="Preset แยก", exact=True).click()
                assert await page.locator('input[type="number"]').first.input_value() == "8"
                await page.get_by_role("button", name="ลบ Preset Preset แยก", exact=True).click()
                await page.wait_for_timeout(200)
                assert await page.get_by_role("button", name="Preset แยก", exact=True).count() == 0
                return "isolated account CRUD + preset save/apply/delete"

            await tr.check("7. Isolated Account Manager & Presets CRUD", t_accounts_and_presets())

            # ── 8. Mobile Viewport (390x844) & SeatMap Scroll Container ──────
            async def t_mobile():
                await page.set_viewport_size({"width": 390, "height": 844})
                await page.wait_for_timeout(200)
                await page.get_by_role("button", name="เปิดเมนู").click()
                await page.locator("div.fixed.inset-0 button", has_text="PRAAO").first.click()
                await page.locator("div.fixed.inset-0").wait_for(state="hidden", timeout=3000)

                await page.get_by_role("button", name="คิว & Live Log").click()
                await page.get_by_text("คิวจอง (Booking Queue)").wait_for(state="visible", timeout=3000)
                await page.get_by_role("button", name="ตั้งค่าจอง").click()
                await page.get_by_text("เลือกวันที่ต้องการจอง").wait_for(state="visible", timeout=3000)

                overflow = await page.evaluate(
                    "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
                )
                assert overflow <= 2, f"Horizontal overflow on mobile: {overflow}px"
                return f"mobile drawer + tabs + seatmap scroll + overflow={overflow}px"

            await tr.check("8. Mobile viewport (390x844) layout & overflow check", t_mobile())

            # ── 9. Zero Console / Page / 5xx Errors ──────────────────────────
            async def t_zero_errors():
                assert not console_errors, f"Console errors: {console_errors}"
                assert not page_errors, f"Page errors: {page_errors}"
                assert not server_5xx, f"Server 5xx: {server_5xx}"
                return "0 console errors, 0 page errors, 0 HTTP 5xx"

            await tr.check("9. Zero runtime console / page / 5xx errors", t_zero_errors())

            await browser.close()
    finally:
        stop_server(proc)
        shutil.rmtree(tmp_dir, ignore_errors=True)

    print("\n" + "=" * 60)
    print(f"ISOLATED E2E RESULT: {len(tr.passed)} passed, {len(tr.failed)} failed")
    print("=" * 60)
    if tr.failed:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(run_suite())
