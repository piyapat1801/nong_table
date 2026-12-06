"""
จองโต๊ะครบขั้นตอน + ดัก tRPC payload เพื่อใช้กับ fast_book.py
รัน: python intercept_request.py
"""
import asyncio
import json
import re
from pathlib import Path
from datetime import datetime, date, timedelta
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeout

SESSION_FILE = Path(__file__).parent / "session.json"
BOOKING_URL = "https://ratchhour.com/services/tables/order"
MONTHS_TH = ["","ม.ค.","ก.พ.","มี.ค.","เม.ย.","พ.ค.","มิ.ย.","ก.ค.","ส.ค.","ก.ย.","ต.ค.","พ.ย.","ธ.ค."]
DAYS_TH   = ["จันทร์","อังคาร","พุธ","พฤหัส","ศุกร์","เสาร์","อาทิตย์"]
MONTHS_FULL_TH = ["","มกราคม","กุมภาพันธ์","มีนาคม","เมษายน","พฤษภาคม","มิถุนายน",
                   "กรกฎาคม","สิงหาคม","กันยายน","ตุลาคม","พฤศจิกายน","ธันวาคม"]
MONTHS_EN = ["","January","February","March","April","May","June",
              "July","August","September","October","November","December"]


def ask(prompt, validator=None, err=""):
    while True:
        v = input(f"  {prompt}: ").strip()
        if not validator or validator(v):
            return v
        print(f"  ⚠️  {err}")


async def main():
    print("="*50)
    print("   🍽️  จองโต๊ะ + ดัก payload")
    print("="*50)

    name   = ask("ชื่อผู้จอง", lambda v: len(v) >= 2, "อย่างน้อย 2 ตัวอักษร")
    seats  = int(ask("จำนวนคน", lambda v: v.isdigit() and 1 <= int(v) <= 30, "1-30"))

    today = date.today()
    print("\n  วันที่ว่าง:")
    dates = []
    for i in range(1, 8):
        d = today + timedelta(days=i)
        print(f"    {i}) {DAYS_TH[d.weekday()]}ที่ {d.day} {MONTHS_TH[d.month]} {d.year+543}")
        dates.append(d)
    day_choice    = int(ask("เลือกวันที่ (1-7)", lambda v: v.isdigit() and 1 <= int(v) <= 7, "1-7"))
    selected_date = dates[day_choice - 1]

    phone = ask("เบอร์โทรศัพท์", lambda v: bool(re.match(r"^0\d{8,9}$", v.replace("-",""))), "เช่น 0812345678")
    note  = input("  Note (กด Enter ข้าม): ").strip()

    print("\n  ⏳ กำลังจอง...\n")

    captured = {}

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            storage_state=str(SESSION_FILE),
            viewport={"width": 390, "height": 844},
            user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1",
        )
        page = await context.new_page()

        async def on_request(req):
            if "trpc" in req.url and req.method == "POST":
                proc = req.url.split("/api/trpc/")[-1].split("?")[0]
                captured.setdefault("requests", []).append({
                    "proc": proc,
                    "url": req.url,
                    "headers": dict(req.headers),
                    "body": req.post_data or "",
                })

        async def on_response(res):
            if "createTableOrder" in res.url:
                try:
                    captured["create_response"] = await res.text()
                    captured["create_status"]   = res.status
                except Exception:
                    pass

        page.on("request",  on_request)
        page.on("response", on_response)

        await page.goto(BOOKING_URL, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_selector('input[name="name"]', timeout=15000)

        # --- เลือกวันที่ ---
        target = datetime(selected_date.year, selected_date.month, selected_date.day)
        await page.locator('[aria-haspopup="dialog"]').first.click()
        await page.wait_for_selector(".rdp", timeout=8000)
        await page.wait_for_timeout(800)
        for _ in range(3):
            caption = await page.locator('[aria-live="polite"]').first.inner_text()
            y_ok = str(target.year) in caption or str(target.year + 543) in caption
            m_ok = MONTHS_EN[target.month] in caption or MONTHS_FULL_TH[target.month] in caption
            if y_ok and m_ok:
                break
            await page.locator('button[name="next-month"]').click()
            await page.wait_for_timeout(400)
        await page.locator("button.rdp-button_reset:not([disabled])").filter(
            has_text=re.compile(rf"^{target.day}$")
        ).first.click()
        await page.wait_for_timeout(600)

        # --- กรอกข้อมูล ---
        await page.locator('input[name="name"]').fill(name)
        await page.locator('input[name="person"]').fill(str(seats))
        await page.locator('input[name="contactPhone"]').fill(phone)
        if note:
            try:
                await page.locator('textarea[placeholder="ไม่ระบุ"]').fill(note)
            except Exception:
                pass

        await page.screenshot(path=str(Path(__file__).parent / "booking_preview.png"))

        # --- ขั้นที่ 1: กด "จองโต๊ะล่วงหน้า" ---
        await page.locator('button:has-text("จองโต๊ะล่วงหน้า")').click()
        await page.wait_for_selector('section:not(.hidden)', timeout=10000)
        await page.wait_for_timeout(800)

        # --- ขั้นที่ 2: กด "ยืนยันการจองที่นั่ง" ---
        await page.wait_for_selector(
            'button:has-text("ยืนยันการจองที่นั่ง"):not([disabled])',
            timeout=20000,
        )
        await page.locator('button:has-text("ยืนยันการจองที่นั่ง")').click()

        # --- รอ redirect ไปหน้าชำระเงิน ---
        try:
            await page.wait_for_url("**/purchase/**", timeout=15000)
            order_id    = page.url.rstrip("/").split("/")[-1]
            payment_url = page.url
            print("="*50)
            print("  ✅ จองสำเร็จ!")
            print(f"  Order ID  : {order_id}")
            print(f"  ลิงก์ชำระ : {payment_url}")
            print("  (ไม่จ่ายเงิน slot คืนอัตโนมัติใน 15 นาที)")
            print("="*50)
            captured["order_id"]    = order_id
            captured["payment_url"] = payment_url
        except PlaywrightTimeout:
            body = await page.inner_text("body")
            print("  ⚠️  ไม่มี redirect")
            print(body[:300])

        # --- บันทึก payload ---
        out = Path(__file__).parent / "captured_request.json"
        out.write_text(json.dumps(captured, ensure_ascii=False, indent=2))
        print(f"\n  📁 บันทึก payload → {out.name}")

        for r in captured.get("requests", []):
            if "createTableOrder" in r["proc"]:
                print(f"\n  🎯 createTableOrder payload:")
                try:
                    print(json.dumps(json.loads(r["body"]), indent=4, ensure_ascii=False))
                except Exception:
                    print(r["body"])

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
