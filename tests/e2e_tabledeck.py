#!/usr/bin/env python3
"""
Full Playwright E2E Test Suite for TableDeck Control Room (server.py + web/dist)
ทดสอบทุกปุ่ม ทุก dialog ทุก tab ทุก API/SSE flow ทั้ง Desktop และ Mobile แบบปลอดภัย
(ไม่จองโต๊ะจริง และคืนค่า shops/*.json กลับสภาพเดิมหลังจบเสมอ)

รันด้วย:
    .\.venv\Scripts\python.exe tests\e2e_tabledeck.py
"""
import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent.parent
PORT = 8799
BASE_URL = f"http://127.0.0.1:{PORT}"
PRAAO_CFG = ROOT / "shops" / "praao.json"
RATCH_CFG = ROOT / "shops" / "ratchhour.json"
TEST_JOBS_FILE = ROOT / "logs" / "e2e-test-jobs.json"
TEST_PRESETS_FILE = ROOT / "logs" / "e2e-test-presets.json"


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
        time.sleep(0.25)
    raise RuntimeError(f"Server at {BASE_URL} did not become ready within {timeout_s}s")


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
            print(f"  [PASS] {name} ({ms:.0f}ms){suffix}")
        except Exception as e:
            ms = (time.perf_counter() - t0) * 1000
            self.failed.append((name, ms, str(e)))
            print(f"  [FAIL] {name} ({ms:.0f}ms) — {e}")
            raise


async def run_suite():
    tr = TestRunner()
    orig_praao = PRAAO_CFG.read_text(encoding="utf-8")
    orig_ratch = RATCH_CFG.read_text(encoding="utf-8")

    if TEST_JOBS_FILE.exists():
        TEST_JOBS_FILE.unlink()
    if TEST_PRESETS_FILE.exists():
        TEST_PRESETS_FILE.unlink()

    env = os.environ.copy()
    env["TABLEDECK_PORT"] = str(PORT)
    env["TABLEDECK_JOBS_FILE"] = str(TEST_JOBS_FILE)
    env["TABLEDECK_PRESETS_FILE"] = str(TEST_PRESETS_FILE)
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
            p_proc.wait(timeout=5)
        except Exception:
            p_proc.kill()

    print(f"Starting TableDeck test server on {BASE_URL}...")
    proc = start_server()

    console_errors = []
    page_errors = []
    server_5xx = []

    try:
        health = wait_for_server()
        print(f"Server healthy: shops={health.get('shops')}")

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(viewport={"width": 1440, "height": 900})
            page = await context.new_page()

            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on(
                "response",
                lambda r: server_5xx.append(f"{r.status} {r.url}")
                if (BASE_URL in r.url and r.status >= 500)
                else None,
            )

            # ── 1. Initial Load & Core Layout ────────────────────────────────
            async def t_load():
                await page.goto(BASE_URL, wait_until="domcontentloaded", timeout=15000)
                await page.get_by_text("TableDeck").first.wait_for(state="visible", timeout=10000)
                await page.get_by_text("ICT").first.wait_for(state="visible", timeout=5000)
                await page.locator('[aria-label="สถานะเชื่อมต่อเซิร์ฟเวอร์"]').wait_for(state="visible", timeout=5000)
                await page.locator('[aria-label="สรุปและปุ่มสั่งจอง"]').wait_for(state="visible", timeout=5000)
                header_shop = await page.locator("header").inner_text()
                assert "PRAAO" in header_shop, f"Expected PRAAO in header, got: {header_shop}"
                # Verify SPA path traversal guard cannot serve server.py
                with urllib.request.urlopen(f"{BASE_URL}/..%2Fserver.py", timeout=5) as r:
                    body = r.read().decode("utf-8", errors="ignore")
                    assert "FastAPI" not in body, "Path traversal leaked server.py!"
                return "TableDeck + ICT/SSE badge + sticky bar + PRAAO active + SPA guard"

            await tr.check("1. Initial page load & ICT clock", t_load())

            # ── 2. Sidebar Collapse / Expand ─────────────────────────────────
            async def t_sidebar_collapse():
                await page.get_by_role("button", name="ย่อแถบด้านข้าง").click()
                await page.get_by_role("button", name="ขยายแถบด้านข้าง").wait_for(state="visible", timeout=3000)
                # Collapsed icons visible
                assert await page.locator('button[title="Login LINE"]').is_visible()
                assert await page.locator('button[title="ตั้งค่าร้าน"]').is_visible()
                await page.get_by_role("button", name="ขยายแถบด้านข้าง").click()
                await page.get_by_role("button", name="ย่อแถบด้านข้าง").wait_for(state="visible", timeout=3000)
                return "collapse + collapsed icons + expand"

            await tr.check("2. Sidebar collapse & expand", t_sidebar_collapse())

            # ── 3. Shop Switching + History View ─────────────────────────────
            async def t_nav_views():
                # Switch to Ratch Hour
                await page.locator("aside button", has_text="Ratch Hour").first.click()
                await page.locator("header", has_text="เปิดจอง 12:00 น.").wait_for(state="visible", timeout=5000)
                # SeatMap should not be rendered for Ratch Hour
                assert await page.get_by_text("แผนผังร้าน PRAAO").count() == 0

                # Switch to History View
                await page.locator("aside button", has_text="ประวัติการจอง").first.click()
                await page.get_by_role("heading", name="ประวัติการจอง").wait_for(state="visible", timeout=5000)

                # Back to Booking View + PRAAO
                await page.locator("aside button", has_text="PRAAO").first.click()
                await page.locator("header", has_text="เปิดจอง 00:00 น.").wait_for(state="visible", timeout=5000)
                await page.get_by_text("แผนผังร้าน PRAAO").wait_for(state="visible", timeout=5000)
                return "PRAAO <-> Ratch Hour <-> History"

            await tr.check("3. Shop switching & History view", t_nav_views())

            # ── 4. Session Check Button (Live SSE) ───────────────────────────
            async def t_check_session():
                check_btn = page.locator('aside button[title="เช็ค Session"]').first
                await check_btn.click()
                await page.get_by_text("Session พร้อมใช้งาน").wait_for(state="visible", timeout=20000)
                # Verify Login button exists and is enabled (don't launch visible login popup)
                login_btn = page.locator("aside button", has_text="Login").first
                assert await login_btn.is_visible() and await login_btn.is_enabled()
                return "PRAAO session checked live via SSE -> valid"

            await tr.check("4. Live Check Session button (SSE)", t_check_session())

            # ── 5. Booking Composer Controls (Date, Dice, Phone, Guests, Arrival) ─
            async def t_composer():
                # Random name dice button
                name_input = page.locator('input[placeholder="สุ่มชื่ออัตโนมัติ"]')
                assert await name_input.input_value() == ""
                await page.locator('button[title="สุ่มชื่อ"]').click()
                rand_val = await name_input.input_value()
                assert len(rand_val) >= 2, f"Random name empty: {rand_val}"

                # Phone input edit
                phone_input = page.locator('input[placeholder="0XXXXXXXXX"]')
                orig_phone = await phone_input.input_value()
                assert len(orig_phone) >= 9

                # Quick guest chips + +/- buttons
                await page.get_by_role("button", name="6 คน", exact=True).click()
                person_input = page.locator('input[type="number"]').first
                assert await person_input.input_value() == "6"

                # + button -> 7, - button -> 6
                plus_btn = person_input.locator("xpath=following-sibling::button")
                minus_btn = person_input.locator("xpath=preceding-sibling::button")
                await plus_btn.click()
                assert await person_input.input_value() == "7"
                await minus_btn.click()
                assert await person_input.input_value() == "6"

                # Back to 10 คน
                await page.get_by_role("button", name="10 คน", exact=True).click()
                assert await person_input.input_value() == "10"

                # Arrival plans toggle
                await page.get_by_role("button", name="รับโต๊ะไม่เกิน 21:00 (+199 บาท)").click()
                await page.get_by_role("button", name="รับโต๊ะไม่เกิน 22:00 (+299 บาท)").click()
                await page.get_by_role("button", name="รับโต๊ะไม่เกิน 20:30 (ฟรี)").click()

                # Date strip: click an already-open date and verify header action text
                open_date_btn = page.locator("button", has_text="เปิดแล้ว").first
                await open_date_btn.click()
                await page.locator("header button", has_text="ยิงจองทันที").wait_for(state="visible", timeout=3000)

                # Auto-open payment toggle (default ON, toggleable, persists in localStorage)
                auto_pay_cb = page.locator("label", has_text="เปิดหน้าจ่ายเงินด้วย Session บอทอัตโนมัติเมื่อจองติด").locator('input[type="checkbox"]')
                assert await auto_pay_cb.is_checked(), "Auto-open payment should default to checked"
                await auto_pay_cb.uncheck()
                assert not await auto_pay_cb.is_checked()
                assert await page.evaluate("() => localStorage.getItem('tabledeck.autoOpenPayment')") == "false"
                await auto_pay_cb.check()
                assert await page.evaluate("() => localStorage.getItem('tabledeck.autoOpenPayment')") == "true"

                # Payment launcher API input validation (400 bad URL / localhost, 404 unknown shop)
                for bad_payload, expected_status in [
                    ({"shop": "praao", "url": "javascript:alert(1)"}, 400),
                    ({"shop": "praao", "url": "http://127.0.0.1:8787/"}, 400),
                    ({"shop": "nope", "url": "https://example.com/pay"}, 404),
                ]:
                    req = urllib.request.Request(
                        f"{BASE_URL}/api/payments/open",
                        data=json.dumps(bad_payload).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    got_status = None
                    try:
                        with urllib.request.urlopen(req, timeout=5) as r:
                            got_status = r.status
                    except urllib.error.HTTPError as he:
                        got_status = he.code
                    assert got_status == expected_status, f"Expected {expected_status} for {bad_payload}, got {got_status}"

                return f"name='{rand_val}', +/-/chips, 3 arrival plans, date strip, auto-open payment toggle + API validation"

            await tr.check("5. Composer controls (date, dice, guests, arrival plans)", t_composer())

            # ── 6. PRAAO Live Seat Map (Refresh, Manual Click, Strict Seats, Clear) ─
            async def t_seatmap():
                # Wait for live seatmap to finish loading (available badge "ว่าง X/113")
                await page.get_by_text("ว่าง ", exact=False).first.wait_for(state="visible", timeout=25000)

                # Test Refresh button
                refresh_btn = page.locator('button[title="รีเฟรชผังโต๊ะสด"]')
                await refresh_btn.click()
                # Wait briefly for refresh spin to finish
                await page.wait_for_timeout(400)
                await page.get_by_text("ว่าง ", exact=False).first.wait_for(state="visible", timeout=25000)

                # Switch to manual mode
                await page.get_by_role("button", name="จิ้มเลือกเอง").click()
                await page.get_by_text("คลิกโต๊ะที่ว่างบนแผนผังเพื่อล็อกเป้าหมาย").wait_for(state="visible", timeout=3000)

                # Validation check: clicking Dry Run with 0 manual seats shows error toast
                await page.locator("header button", has_text="Dry Run").click()
                await page.get_by_text("โหมดจิ้มเลือกเอง: กรุณาคลิกเลือกโต๊ะบนแผนผังอย่างน้อย 1 โต๊ะ").wait_for(
                    state="visible", timeout=4000
                )

                # Click an available SVG seat directly on the map (+ hover preview)
                avail_seats = page.locator('svg g[style*="cursor: pointer"]')
                cnt = await avail_seats.count()
                assert cnt > 0, "No clickable available seats rendered in SVG"
                await avail_seats.first.hover()
                await avail_seats.first.click()
                await page.get_by_text("โต๊ะที่จิ้มไว้:").wait_for(state="visible", timeout=3000)

                # Toggle strict_seats checkbox ON & OFF
                strict_label = page.locator("label", has_text="เอาเฉพาะโต๊ะนี้เท่านั้น")
                await strict_label.wait_for(state="visible", timeout=3000)
                strict_cb = strict_label.locator('input[type="checkbox"]')
                assert not await strict_cb.is_checked()
                await strict_cb.check()
                assert await strict_cb.is_checked()
                await strict_cb.uncheck()
                assert not await strict_cb.is_checked()

                # Click Clear ("ล้าง") button
                await page.get_by_role("button", name="ล้าง").click()
                await page.get_by_text("คลิกโต๊ะที่ว่างบนแผนผังเพื่อล็อกเป้าหมาย").wait_for(state="visible", timeout=3000)

                # Back to Auto mode
                await page.get_by_role("button", name="อัตโนมัติ (หน้าเวที)").click()
                await page.get_by_text("บอทจะเลือก:").wait_for(state="visible", timeout=5000)
                return f"{cnt} available SVG seats, click + strict_seats + clear + auto"

            await tr.check("6. PRAAO interactive seatmap (all controls)", t_seatmap())

            # ── 7. Settings Dialog (Cancel, Edit, Save, Persist, Restore) ────
            async def t_settings():
                # Open settings & test Cancel
                await page.locator('aside button[title="ตั้งค่าร้าน"]').click()
                await page.get_by_text("⚡ Speed Engine").wait_for(state="visible", timeout=3000)
                await page.get_by_role("button", name="ยกเลิก").click()
                await page.get_by_text("⚡ Speed Engine").wait_for(state="hidden", timeout=3000)

                # Re-open, edit Speed Engine fields, Save
                await page.locator('aside button[title="ตั้งค่าร้าน"]').click()
                await page.get_by_text("⚡ Speed Engine").wait_for(state="visible", timeout=3000)

                burst_input = page.locator('input[placeholder="-15, 10, 40, 80"]')
                orig_burst = await burst_input.input_value()
                await burst_input.fill("-20, 5, 35, 75")

                resync_input = page.locator('input[aria-label="Re-sync ก่อนยิง (วินาที)"]')
                orig_resync = await resync_input.input_value()
                await resync_input.fill("18")

                rtt_cb = page.locator("label", has_text="ชดเชย RTT ขาไป").locator('input[type="checkbox"]')
                assert await rtt_cb.is_checked()
                await rtt_cb.uncheck()

                await page.get_by_role("button", name="บันทึกการตั้งค่า").click()
                await page.get_by_text("⚡ Speed Engine").wait_for(state="hidden", timeout=5000)
                await page.get_by_text("บันทึกการตั้งค่า PRAAO").wait_for(state="visible", timeout=4000)

                saved = json.loads(PRAAO_CFG.read_text(encoding="utf-8"))
                assert saved["timing"]["burst_offsets_ms"] == [-20, 5, 35, 75], saved["timing"]
                assert saved["timing"]["resync_before_secs"] == 18, saved["timing"]
                assert saved["timing"]["rtt_lead"] is False

                # Restore through UI
                await page.locator('aside button[title="ตั้งค่าร้าน"]').click()
                await burst_input.fill(orig_burst)
                await resync_input.fill(orig_resync)
                await rtt_cb.check()
                await page.get_by_role("button", name="บันทึกการตั้งค่า").click()
                await page.get_by_text("⚡ Speed Engine").wait_for(state="hidden", timeout=5000)
                restored = json.loads(PRAAO_CFG.read_text(encoding="utf-8"))
                assert restored["timing"]["rtt_lead"] is True
                assert restored["timing"]["resync_before_secs"] == int(orig_resync)
                return "cancel + edit burst/resync/rtt_lead + persist + restore"

            await tr.check("7. Settings dialog (Speed Engine round-trip)", t_settings())

            # ── 8. PRAAO Dry Run Job -> SSE Live Log -> Telemetry -> Delete ──
            async def t_praao_dry_run():
                # Ensure open date is selected
                await page.locator("button", has_text="เปิดแล้ว").last.click()
                await page.locator("header button", has_text="Dry Run").click()

                # Wait for Dry Run to finish via SSE
                await page.get_by_text("Dry Run ผ่าน").first.wait_for(state="visible", timeout=35000)

                # Verify Telemetry chip (RTT / ±ms / lead) & Cascade preview
                rtt_chip = page.get_by_text("RTT ", exact=False).first
                await rtt_chip.wait_for(state="visible", timeout=5000)
                chip_txt = await rtt_chip.inner_text()
                live_log_txt = await page.locator("div.font-mono", has_text="DRY RUN ผ่าน").first.inner_text()
                assert "DRY RUN ผ่าน" in live_log_txt

                # Verify Copy Log button is visible & enabled
                copy_log_btn = page.locator('button[title="คัดลอก Log ทั้งหมด"]')
                assert await copy_log_btn.is_visible() and await copy_log_btn.is_enabled()

                # Delete job from queue
                del_btn = page.locator('button[title="ลบออกจากรายการ"]').first
                await del_btn.click()
                await page.get_by_text("ยังไม่มีคิวจอง").wait_for(state="visible", timeout=5000)
                return f"telemetry='{chip_txt}' + live log + delete"

            await tr.check("8. PRAAO Dry Run -> SSE Telemetry -> Delete", t_praao_dry_run())

            # ── 9. Queued Future Job (Countdown) -> Cancel -> Delete ─────────
            async def t_queue_cancel():
                # Pick a future non-open date inside <main> ("เปิด 00:00" on PRAAO or "เปิด 12:00" on Ratch Hour)
                future_btns = page.locator("main button", has_text="เปิด 00:00")
                if await future_btns.count() == 0:
                    await page.locator("aside button", has_text="Ratch Hour").first.click()
                    future_btns = page.locator("main button", has_text="เปิด 12:00")
                assert await future_btns.count() > 0, "No future countdown date available"
                await future_btns.first.click()
                await page.locator("header button", has_text="ตั้งคิวจอง").wait_for(state="visible", timeout=3000)

                # Enqueue future job (will sit in countdown for hours; we cancel immediately)
                await page.locator("header button", has_text="ตั้งคิวจอง").click()
                await page.get_by_text("รอเวลาเปิดจอง").first.wait_for(state="visible", timeout=5000)

                # Test duplicate-job confirmation dialog when trying to queue same shop+date again
                await page.locator('[aria-label="สรุปและปุ่มสั่งจอง"] button', has_text="ตั้งคิวจอง").click()
                await page.get_by_text("มีคิวจองสำหรับร้านและวันนี้อยู่แล้ว").wait_for(state="visible", timeout=3000)
                await page.get_by_role("dialog").get_by_role("button", name="ยกเลิก").click()
                await page.get_by_text("มีคิวจองสำหรับร้านและวันนี้อยู่แล้ว").wait_for(state="hidden", timeout=3000)

                # Click Cancel (Square) button
                cancel_btn = page.locator('button[title="ยกเลิกงานนี้"]').first
                await cancel_btn.click()
                await page.get_by_text("ยกเลิกแล้ว").first.wait_for(state="visible", timeout=5000)

                # Delete cancelled job
                await page.locator('button[title="ลบออกจากรายการ"]').first.click()
                await page.get_by_text("ยังไม่มีคิวจอง").wait_for(state="visible", timeout=5000)
                return "queued countdown -> duplicate guard dialog -> cancelled via SSE -> deleted"

            await tr.check("9. Future Job Queue -> Cancel -> Delete", t_queue_cancel())

            # ── 10. Ratch Hour Check Session + Dry Run Error Handling ────────
            async def t_ratchhour_ui():
                await page.locator("aside button", has_text="Ratch Hour").first.click()
                await page.locator("header", has_text="เปิดจอง 12:00 น.").wait_for(state="visible", timeout=5000)

                # Check Session on Ratch Hour
                await page.locator('aside button[title="เช็ค Session"]').first.click()
                await page.get_by_text("Session พร้อมใช้งาน").wait_for(state="visible", timeout=20000)

                # Click Dry Run on Ratch Hour (outside 12:00-17:00 should cleanly show failed/closed or pass if 12-17)
                await page.locator("header button", has_text="Dry Run").click()
                # Wait for either Dry Run ผ่าน or ล้มเหลว
                await page.locator("span", has_text="Dry Run ผ่าน").or_(
                    page.locator("span", has_text="ล้มเหลว")
                ).first.wait_for(state="visible", timeout=35000)

                is_pass = await page.locator("span", has_text="Dry Run ผ่าน").count() > 0
                # Delete job cleanly
                await page.locator('button[title="ลบออกจากรายการ"]').first.click()
                await page.get_by_text("ยังไม่มีคิวจอง").wait_for(state="visible", timeout=5000)
                return "session valid + Dry Run " + ("passed (in hours)" if is_pass else "cleanly reported closed outside 12:00-17:00")

            await tr.check("10. Ratch Hour session check & Dry Run handling", t_ratchhour_ui())

            # ── 10b. Far-Future Calendar (+14d) + Persistence Across Restart ─
            async def t_calendar_and_persist():
                nonlocal proc
                # Switch to Ratch Hour and pick today + 14 days via calendar input
                await page.locator("aside button", has_text="Ratch Hour").first.click()
                await page.locator("header", has_text="เปิดจอง 12:00 น.").wait_for(state="visible", timeout=5000)

                tz_th = timezone(timedelta(hours=7))
                far_date = (datetime.now(tz_th).date() + timedelta(days=14)).strftime("%Y-%m-%d")
                cal_input = page.locator('input[aria-label="เลือกวันอื่นจากปฏิทิน"]')
                await cal_input.fill(far_date)

                # Blue custom-date banner + multi-day countdown ("วัน")
                await page.get_by_text("วันที่เลือก:").wait_for(state="visible", timeout=3000)
                await page.get_by_text("จะเปิดจอง").wait_for(state="visible", timeout=3000)
                await page.locator("header button", has_text="ตั้งคิวจอง").click()
                await page.get_by_text("รอเวลาเปิดจอง").first.wait_for(state="visible", timeout=5000)

                # Wait briefly for countdown phase to persist on disk
                await page.wait_for_timeout(400)
                assert TEST_JOBS_FILE.exists(), "scheduled_jobs.json was not written"
                saved = json.loads(TEST_JOBS_FILE.read_text(encoding="utf-8"))
                assert any(j.get("target_date") == far_date for j in saved), f"Job not persisted: {saved}"

                # Close page cleanly (simulate closing browser before reboot) then restart server
                await page.goto("about:blank")
                stop_server(proc)
                proc = start_server()
                wait_for_server()

                # Re-open page and verify auto-restore!
                await page.goto(BASE_URL, wait_until="domcontentloaded", timeout=15000)
                await page.get_by_text("กู้คืนจากไฟล์").first.wait_for(state="visible", timeout=8000)
                await page.get_by_text("รอเวลาเปิดจอง").first.wait_for(state="visible", timeout=5000)
                await page.get_by_text("กู้คืนคิวจองจากไฟล์หลังเปิดเซิร์ฟเวอร์ใหม่").first.wait_for(state="visible", timeout=5000)

                # Cancel and delete restored job cleanly
                await page.locator('button[title="ยกเลิกงานนี้"]').first.click()
                await page.get_by_text("ยกเลิกแล้ว").first.wait_for(state="visible", timeout=5000)
                await page.locator('button[title="ลบออกจากรายการ"]').first.click()
                await page.get_by_text("ยังไม่มีคิวจอง").wait_for(state="visible", timeout=5000)
                return f"far_date={far_date} -> saved -> server restarted -> auto-resumed -> cleaned"

            await tr.check("10b. Far-future calendar (+14d) & auto-resume across restart", t_calendar_and_persist())

            # ── 10c. Multi-Account Manager CRUD (cleanly deleted after) ──────
            async def t_accounts_dialog():
                await page.get_by_role("button", name="+ จัดการ / เพิ่มบัญชี").click()
                await page.get_by_text("จัดการบัญชี — PRAAO").wait_for(state="visible", timeout=3000)

                await page.locator('input[placeholder*="ชื่อเรียกบัญชี"]').fill("บัญชีทดสอบ E2E")
                await page.locator('input[placeholder*="เบอร์โทรประจำบัญชี"]').fill("0899998888")
                await page.get_by_role("button", name="เพิ่มบัญชี", exact=True).click()
                await page.get_by_text("บัญชีทดสอบ E2E").first.wait_for(state="visible", timeout=5000)

                # Close dialog and verify multi-account chip appears in composer
                await page.keyboard.press("Escape")
                await page.get_by_text("บัญชีทดสอบ E2E").first.wait_for(state="visible", timeout=3000)

                # Reopen dialog and delete the test account cleanly
                await page.get_by_role("button", name="+ จัดการ / เพิ่มบัญชี").click()
                await page.get_by_text("จัดการบัญชี — PRAAO").wait_for(state="visible", timeout=3000)
                await page.locator('button[title="ลบบัญชีนี้"]').first.click()
                await page.get_by_role("button", name="ยืนยันลบ", exact=True).click()
                await page.wait_for_timeout(300)
                assert await page.get_by_text("บัญชีทดสอบ E2E").count() == 0, "Test account was not deleted"
                await page.keyboard.press("Escape")
                return "create -> chip visible -> delete cleanly"

            await tr.check("10c. Multi-account manager CRUD", t_accounts_dialog())

            # ── 10d. Presets Save -> Apply -> Delete ─────────────────────────
            async def t_presets():
                await page.get_by_role("button", name="8 คน", exact=True).click()
                await page.get_by_role("button", name="บันทึก Preset", exact=True).click()
                await page.locator('input[placeholder*="ชื่อ Preset"]').fill("ศุกร์ 8 คน E2E")
                await page.locator("form button", has_text="บันทึก").click()
                await page.get_by_role("button", name="ศุกร์ 8 คน E2E", exact=True).wait_for(state="visible", timeout=5000)

                # Change person to 4 then apply preset -> jumps back to 8
                await page.get_by_role("button", name="4 คน", exact=True).click()
                person_input = page.locator('input[type="number"]').first
                assert await person_input.input_value() == "4"
                await page.get_by_role("button", name="ศุกร์ 8 คน E2E", exact=True).click()
                assert await person_input.input_value() == "8"

                # Delete preset cleanly
                await page.get_by_role("button", name="ลบ Preset ศุกร์ 8 คน E2E", exact=True).click()
                await page.wait_for_timeout(300)
                assert await page.get_by_role("button", name="ศุกร์ 8 คน E2E", exact=True).count() == 0
                return "save -> apply (4->8) -> delete"

            await tr.check("10d. Server-side Presets save/apply/delete", t_presets())

            # ── 10e. Job In-Place Edit, Keep-Awake Health, Retry/Clone & History Search ─
            async def t_edit_retry_history():
                far_date = (datetime.now(timezone(timedelta(hours=7))).date() + timedelta(days=18)).strftime("%Y-%m-%d")
                cal_input = page.locator('input[type="date"][aria-label="เลือกวันอื่นจากปฏิทิน"]')
                await cal_input.fill(far_date)
                await page.locator("header button", has_text="ตั้งคิวจอง").click()
                await page.get_by_text("รอเวลาเปิดจอง").first.wait_for(state="visible", timeout=5000)

                # Verify Keep-Awake health endpoint reports active while countdown job runs
                with urllib.request.urlopen(f"{BASE_URL}/api/health", timeout=5) as r:
                    h = json.loads(r.read().decode("utf-8"))
                    assert h.get("keep_awake_active") is True, f"Expected keep_awake_active=True, got {h}"

                # Edit scheduled job in-place
                await page.locator('button[title="แก้ไขคิวจอง"]').first.click()
                await page.get_by_text("แก้ไขคิวจอง #").wait_for(state="visible", timeout=3000)
                edit_modal = page.locator("div.fixed.inset-0").last
                await edit_modal.locator('input[placeholder="เว้นว่าง = สุ่มใหม่"]').fill("ชื่อแก้ใหม่")
                await edit_modal.get_by_role("button", name="บันทึกการแก้ไข").click()
                await page.get_by_text("ชื่อแก้ใหม่").first.wait_for(state="visible", timeout=5000)

                # Cancel -> Clone -> Retry -> Cancel & delete all cleanly
                await page.locator('button[title="ยกเลิกงานนี้"]').first.click()
                await page.get_by_text("ยกเลิกแล้ว").first.wait_for(state="visible", timeout=5000)
                await page.locator('button[title="โหลดค่ากลับลงฟอร์ม (Clone)"]').first.click()
                name_input = page.locator('input[placeholder="สุ่มชื่ออัตโนมัติ"]')
                assert await name_input.input_value() == "ชื่อแก้ใหม่"

                await page.locator('button[title="ยิงซ้ำทันที (Retry)"]').first.click()
                await page.get_by_text("รอเวลาเปิดจอง").first.wait_for(state="visible", timeout=5000)
                await page.locator('button[title="ยกเลิกงานนี้"]').first.click()
                await page.wait_for_timeout(300)
                # Clean up both jobs
                for _ in range(2):
                    del_btn = page.locator('button[title="ลบออกจากรายการ"]').first
                    if await del_btn.count() > 0:
                        await del_btn.click()
                        await page.wait_for_timeout(150)
                await page.get_by_text("ยังไม่มีคิวจอง").wait_for(state="visible", timeout=5000)

                # History view search box check
                await page.locator("aside button", has_text="ประวัติการจอง").first.click()
                search_inp = page.locator('input[placeholder*="ค้นหาชื่อผู้จอง"]')
                await search_inp.wait_for(state="visible", timeout=3000)
                await search_inp.fill("zzz_no_match_e2e")
                await search_inp.fill("")
                await page.locator("aside button", has_text="PRAAO").first.click()
                return "keep_awake=True + edit modal + clone + retry + history search"

            await tr.check("10e. Job edit, keep-awake, clone/retry & history search", t_edit_retry_history())

            # ── 11. Mobile Viewport Drawer & Overflow Check (390x844) ────────
            async def t_mobile():
                await page.set_viewport_size({"width": 390, "height": 844})
                await page.wait_for_timeout(200)
                menu_btn = page.get_by_role("button", name="เปิดเมนู")
                await menu_btn.wait_for(state="visible", timeout=3000)
                await menu_btn.click()
                # Mobile drawer opens -> switch back to PRAAO -> drawer closes
                drawer_praao = page.locator("div.fixed.inset-0 button", has_text="PRAAO").first
                await drawer_praao.wait_for(state="visible", timeout=3000)
                await drawer_praao.click()
                await page.locator("div.fixed.inset-0").wait_for(state="hidden", timeout=3000)

                # Mobile Tab Switcher (ตั้งค่าจอง <-> คิว & Live Log)
                await page.get_by_role("button", name="คิว & Live Log").click()
                await page.get_by_text("คิวจอง (Booking Queue)").wait_for(state="visible", timeout=3000)
                await page.get_by_role("button", name="ตั้งค่าจอง").click()
                await page.get_by_text("เลือกวันที่ต้องการจอง").wait_for(state="visible", timeout=3000)

                overflow = await page.evaluate(
                    "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
                )
                assert overflow <= 2, f"Horizontal overflow on mobile: {overflow}px"
                return f"drawer + mobile tabs + sticky bar + overflow={overflow}px"

            await tr.check("11. Mobile viewport (390x844) drawer & layout", t_mobile())

            # ── 12. Zero Console / Page / 5xx Errors ─────────────────────────
            async def t_errors():
                assert not console_errors, f"Console errors: {console_errors}"
                assert not page_errors, f"Page errors: {page_errors}"
                assert not server_5xx, f"Server 5xx: {server_5xx}"
                return "0 console errors, 0 page errors, 0 HTTP 5xx"

            await tr.check("12. Zero runtime console / page / 5xx errors", t_errors())

            await browser.close()
    finally:
        # Always restore shop configs & terminate test server cleanly
        PRAAO_CFG.write_text(orig_praao, encoding="utf-8")
        RATCH_CFG.write_text(orig_ratch, encoding="utf-8")
        stop_server(proc)
        for f in (TEST_JOBS_FILE, TEST_PRESETS_FILE):
            if f.exists():
                try:
                    f.unlink()
                except Exception:
                    pass

    print("\n" + "=" * 60)
    print(f"E2E RESULT: {len(tr.passed)} passed, {len(tr.failed)} failed")
    print("=" * 60)
    if tr.failed:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(run_suite())
