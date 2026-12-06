"""
Playwright automation for ratchhour.com table booking.
Requires a saved session (cookies) from session_setup.py.
"""

from pathlib import Path
from datetime import datetime, timedelta, date as date_type
import re
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeout

SESSION_FILE = Path(__file__).parent / "session.json"
BOOKING_URL = "https://ratchhour.com/services/tables/order"


class BookingError(Exception):
    pass


async def book_table(name: str, seats: int, date: str, phone: str, note: str = "") -> dict:
    if not SESSION_FILE.exists():
        raise BookingError("ยังไม่มี session กรุณารัน session_setup.py ก่อน")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            storage_state=str(SESSION_FILE),
            viewport={"width": 390, "height": 844},
            user_agent=(
                "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
            ),
        )
        page = await context.new_page()

        try:
            await page.goto(BOOKING_URL, wait_until="domcontentloaded", timeout=30000)

            if "/auth" in page.url or "signin" in page.url:
                raise BookingError("Session หมดอายุ กรุณารัน session_setup.py อีกครั้ง")

            await page.wait_for_selector('input[name="name"]', timeout=15000)

            # --- 1. เลือกวันที่ ---
            await _select_date(page, date)

            # --- 2. กรอกชื่อ ---
            await page.locator('input[name="name"]').fill(name)

            # --- 3. กรอกจำนวนคน ---
            await page.locator('input[name="person"]').fill(str(seats))

            # --- 4. กรอกเบอร์โทร ---
            await page.locator('input[name="contactPhone"]').fill(phone)

            # --- 5. กรอก note ---
            if note:
                try:
                    await page.locator('textarea[placeholder="ไม่ระบุ"]').fill(note)
                except Exception:
                    pass

            # screenshot ก่อน submit
            await page.screenshot(path=str(Path(__file__).parent / "booking_preview.png"))

            # --- 6. กด "จองโต๊ะล่วงหน้า" เพื่อไปหน้า summary ---
            await page.locator('button:has-text("จองโต๊ะล่วงหน้า")').click()

            # รอ section summary ปรากฏ (เปลี่ยนจาก hidden → visible)
            await page.wait_for_selector('section:not(.hidden)', timeout=10000)
            await page.wait_for_timeout(800)

            # --- 7. รอปุ่มยืนยันไม่ disabled แล้วคลิก ---
            await page.wait_for_selector(
                'button:has-text("ยืนยันการจองที่นั่ง"):not([disabled])',
                timeout=20000,
            )
            await page.locator('button:has-text("ยืนยันการจองที่นั่ง")').click()

            # รอ redirect ไปหน้าชำระเงิน
            try:
                await page.wait_for_url("**/purchase/**", timeout=15000)
                order_id = page.url.rstrip("/").split("/")[-1]
                return {
                    "success": True,
                    "message": "จองสำเร็จ! กรุณาชำระเงินมัดจำ 500 บาท",
                    "order_id": order_id,
                    "payment_url": page.url,
                }
            except PlaywrightTimeout:
                body = await page.inner_text("body")
                if "สำเร็จ" in body or "จองแล้ว" in body:
                    return {"success": True, "message": "จองสำเร็จ!", "order_id": None, "payment_url": None}
                error_text = await _get_alert_text(page)
                raise BookingError(error_text or "ไม่ทราบสถานะการจอง กรุณาตรวจสอบที่เว็บไซต์")

        except BookingError:
            raise
        except Exception as e:
            await page.screenshot(path=str(Path(__file__).parent / "error.png"))
            raise BookingError(f"เกิดข้อผิดพลาด: {e}")
        finally:
            await browser.close()


async def _select_date(page, date_str: str):
    """เปิด date picker (Vaul drawer + react-day-picker) แล้วเลือกวันที่"""
    target = datetime.strptime(date_str, "%Y-%m-%d")

    # คลิก div ที่เป็น trigger จริง (aria-haspopup="dialog")
    await page.locator('[aria-haspopup="dialog"]').first.click()

    # รอ drawer animation เสร็จ (data-vaul-animate="true")
    await page.wait_for_selector(".rdp", timeout=8000)
    await page.wait_for_timeout(800)

    # navigate เดือนถ้าจำเป็น
    for _ in range(3):
        caption = await page.locator('[aria-live="polite"]').first.inner_text()
        if _month_match(caption, target):
            break
        await page.locator('button[name="next-month"]').click()
        await page.wait_for_timeout(400)

    # คลิกวันที่ถูกต้อง — ใช้ filter has_text แทน :has-text ใน selector
    # เพื่อ match ตัวเลขตรงๆ (ป้องกัน 1 match กับ 12, 13 ...)
    day_btn = page.locator("button.rdp-button_reset:not([disabled])").filter(
        has_text=re.compile(rf"^{target.day}$")
    ).first
    await day_btn.click()
    await page.wait_for_timeout(600)


def _month_match(caption_text: str, target: datetime) -> bool:
    """ตรวจว่า caption ของ calendar ตรงกับเดือน/ปีที่ต้องการ"""
    months_th = ["", "มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน",
                 "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม"]
    months_en = ["", "January", "February", "March", "April", "May", "June",
                 "July", "August", "September", "October", "November", "December"]
    year_be = str(target.year + 543)
    year_ce = str(target.year)
    month_th = months_th[target.month]
    month_en = months_en[target.month]
    return (
        (month_th in caption_text or month_en in caption_text)
        and (year_be in caption_text or year_ce in caption_text)
    )


async def _get_alert_text(page) -> str:
    try:
        return await page.locator('[role="alert"], [class*="error"]').first.inner_text(timeout=2000)
    except Exception:
        return ""


async def get_available_dates() -> list:
    today = date_type.today()
    return [(today + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(1, 8)]
