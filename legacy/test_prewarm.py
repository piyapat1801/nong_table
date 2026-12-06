"""
ทดสอบ pre-warm + pre-click โดยไม่ยิง booking จริง
รัน: python test_prewarm.py
"""
import asyncio
import re
from datetime import datetime, date, timedelta, timezone
from pathlib import Path
import json

from playwright.async_api import async_playwright

SESSION_FILE  = Path(__file__).parent / "session.json"
BOOKING_URL   = "https://ratchhour.com/services/tables/order"
TZ_THAI       = timezone(timedelta(hours=7))

MONTHS_EN      = ["","January","February","March","April","May","June",
                   "July","August","September","October","November","December"]
MONTHS_FULL_TH = ["","มกราคม","กุมภาพันธ์","มีนาคม","เมษายน","พฤษภาคม","มิถุนายน",
                   "กรกฎาคม","สิงหาคม","กันยายน","ตุลาคม","พฤศจิกายน","ธันวาคม"]


async def main():
    target = date.today() + timedelta(days=1)  # จองพรุ่งนี้ (ทดสอบเท่านั้น)
    payload_name = "ทดสอบ"
    payload_phone = "0956354614"

    print(f"  ทดสอบ pre-warm กับวันที่: {target}")
    print(f"  (จะไม่ยิง booking จริง)\n")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            storage_state=str(SESSION_FILE),
            viewport={"width": 390, "height": 844},
            user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1",
        )
        page = await context.new_page()

        # 1. โหลดหน้า
        t0 = datetime.now(TZ_THAI)
        await page.goto(BOOKING_URL, wait_until="domcontentloaded", timeout=20000)
        await page.wait_for_selector('input[name="name"]', timeout=10000)
        print(f"  ✓ โหลดหน้า ({(datetime.now(TZ_THAI)-t0).total_seconds():.1f}s)")

        # 2. เลือกวันที่
        await page.locator('[aria-haspopup="dialog"]').first.click()
        await page.wait_for_selector(".rdp", timeout=8000)
        await page.wait_for_timeout(600)
        for _ in range(3):
            caption = await page.locator('[aria-live="polite"]').first.inner_text()
            y_ok = str(target.year) in caption or str(target.year + 543) in caption
            m_ok = MONTHS_EN[target.month] in caption or MONTHS_FULL_TH[target.month] in caption
            if y_ok and m_ok:
                break
            await page.locator('button[name="next-month"]').click()
            await page.wait_for_timeout(300)
        await page.locator("button.rdp-button_reset:not([disabled])").filter(
            has_text=re.compile(rf"^{target.day}$")
        ).first.click()
        await page.wait_for_timeout(400)
        print(f"  ✓ เลือกวันที่ {target}")

        # 3. กรอก form
        await page.locator('input[name="name"]').fill(payload_name)
        await page.locator('input[name="person"]').fill("2")
        await page.locator('input[name="contactPhone"]').fill(payload_phone)
        print(f"  ✓ กรอก form เสร็จ")

        # 4. pre-click "จองโต๊ะล่วงหน้า"
        t1 = datetime.now(TZ_THAI)
        await page.locator('button:has-text("จองโต๊ะล่วงหน้า")').click()
        print(f"  ✓ คลิก จองโต๊ะล่วงหน้า แล้ว")

        try:
            await page.wait_for_selector('section:not(.hidden)', timeout=10000)
            print(f"  ✓ section โชว์แล้ว ({(datetime.now(TZ_THAI)-t1).total_seconds():.2f}s)")
        except Exception as e:
            print(f"  ❌ section ไม่โชว์: {e}")
            await browser.close()
            return

        # 5. ตรวจสถานะปุ่มยืนยัน
        btn = page.locator('button:has-text("ยืนยันการจองที่นั่ง")')
        try:
            disabled = await btn.get_attribute("disabled", timeout=3000)
            state = "disabled ❌ (ยังรอได้)" if disabled is not None else "enabled ✅ (พร้อมยิงทันที)"
            print(f"  ปุ่มยืนยัน: {state}")
        except Exception:
            print(f"  ❌ ไม่พบปุ่มยืนยัน")

        # 6. screenshot
        shot = Path(__file__).parent / "test_prewarm.png"
        await page.screenshot(path=str(shot))
        print(f"\n  📸 screenshot → test_prewarm.png")
        print(f"  ✅ pre-warm test เสร็จ — ไม่ได้ยิงจริง")

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
