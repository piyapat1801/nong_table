#!/usr/bin/env python3
"""
Login + Inspect หน้าจองโต๊ะของแต่ละร้าน เพื่อเก็บ URL, selectors, ปฏิทิน และ API endpoints

ตัวอย่างการใช้งาน:
    python inspect_page.py --shop praao --url https://praao-ratchayothin.com/
    python inspect_page.py --shop ratchhour
"""
import argparse
import asyncio
import json
from datetime import datetime
from pathlib import Path

from playwright.async_api import async_playwright

from engine.profile import load_profile, SHOPS_DIR, TZ_THAI
from engine.session import get_session_file, ROOT_DIR

LOGS_DIR = ROOT_DIR / "logs"
MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1"
)


async def dump_dom(page) -> dict:
    return await page.evaluate("""() => {
        const clean = s => (s || '').replace(/\\s+/g, ' ').trim();
        const inputs = Array.from(document.querySelectorAll('input, textarea, select')).map(el => {
            const lbl = el.closest('label') || (el.id ? document.querySelector(`label[for="${el.id}"]`) : null);
            return {
                tag: el.tagName.toLowerCase(),
                type: el.getAttribute('type') || '',
                name: el.getAttribute('name') || '',
                id: el.id || '',
                placeholder: el.getAttribute('placeholder') || '',
                value: (el.value || '').slice(0, 80),
                ariaLabel: el.getAttribute('aria-label') || '',
                label: clean(lbl ? lbl.innerText : (el.parentElement ? el.parentElement.innerText : '')).slice(0, 100),
                checked: !!el.checked,
                disabled: !!el.disabled,
                className: (el.className || '').toString().slice(0, 120),
            };
        });
        const buttons = Array.from(document.querySelectorAll('button, [role="button"], [aria-haspopup="dialog"]')).map(el => ({
            tag: el.tagName.toLowerCase(),
            type: el.getAttribute('type') || '',
            name: el.getAttribute('name') || '',
            role: el.getAttribute('role') || '',
            ariaHaspopup: el.getAttribute('aria-haspopup') || '',
            disabled: el.hasAttribute('disabled') || el.getAttribute('aria-disabled') === 'true',
            text: clean(el.innerText).slice(0, 80),
            className: (el.className || '').toString().slice(0, 120),
        }));
        const dialogs = Array.from(document.querySelectorAll('[role="dialog"], .rdp, [aria-live="polite"]')).map(el => ({
            tag: el.tagName.toLowerCase(),
            role: el.getAttribute('role') || '',
            ariaLive: el.getAttribute('aria-live') || '',
            className: (el.className || '').toString().slice(0, 120),
            text: clean(el.innerText).slice(0, 200),
        }));
        return {
            url: location.href,
            title: document.title,
            hasRdp: !!document.querySelector('.rdp'),
            hasNextData: !!document.querySelector('#__NEXT_DATA__'),
            inputs,
            buttons,
            dialogs,
            bodyTextSample: clean(document.body ? document.body.innerText : '').slice(0, 2500),
        };
    }""")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shop", default="ratchhour", help="ชื่อร้าน (เช่น ratchhour, praao)")
    ap.add_argument("--url", default="", help="URL เริ่มต้น (จำเป็นถ้ายังไม่มี shops/<shop>.json)")
    args = ap.parse_args()

    url = args.url.strip()
    if not url:
        if (SHOPS_DIR / f"{args.shop}.json").exists():
            url = load_profile(args.shop).booking_url
        else:
            raise SystemExit(f"❌ ไม่พบ shops/{args.shop}.json — กรุณาระบุ --url ด้วย")

    LOGS_DIR.mkdir(exist_ok=True)
    existing_sess = get_session_file(args.shop)
    write_sess = get_session_file(args.shop, for_write=True)

    api_calls = []

    def on_request(req):
        u = req.url
        if any(k in u.lower() for k in ("/api/", "trpc", "graphql", "table", "booking", "reserv")):
            if req.resource_type in ("fetch", "xhr"):
                entry = {
                    "method": req.method,
                    "url": u,
                }
                try:
                    pd = req.post_data
                    if pd:
                        entry["post_data"] = pd[:600]
                except Exception:
                    pass
                api_calls.append(entry)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        ctx_kwargs = {
            "viewport": {"width": 390, "height": 844},
            "user_agent": MOBILE_UA,
        }
        if existing_sess.exists():
            ctx_kwargs["storage_state"] = str(existing_sess)
            print(f"  🔑 โหลด session เดิมจาก {existing_sess.relative_to(ROOT_DIR)}")

        context = await browser.new_context(**ctx_kwargs)
        page = await context.new_page()
        page.on("request", on_request)

        print(f"  🌐 กำลังเปิด: {url}")
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)

        print("\n" + "=" * 56)
        print(f"  ร้าน: {args.shop}")
        print("  1. Login ด้วย LINE ในหน้าต่างเบราว์เซอร์ (ถ้ายังไม่ได้ login)")
        print("  2. กดเข้าไปจนถึง 'หน้าจองโต๊ะ' ที่เห็นฟอร์มกรอกข้อมูล")
        print("  3. กลับมากด Enter ที่นี่ เพื่อบันทึก session + เก็บข้อมูลหน้าเว็บ")
        print("=" * 56)
        input("\n  กด Enter เมื่ออยู่หน้าจองโต๊ะแล้ว...")

        # บันทึก session แยกต่อร้าน
        storage = await context.storage_state()
        write_sess.write_text(json.dumps(storage, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  ✅ บันทึก session → {write_sess.relative_to(ROOT_DIR)}")

        booking_snap = await dump_dom(page)
        shot_main = LOGS_DIR / f"inspect-{args.shop}.png"
        await page.screenshot(path=str(shot_main), full_page=True)
        print(f"  📸 บันทึกภาพหน้าจอง → {shot_main.relative_to(ROOT_DIR)}")

        # เก็บหน้าปฏิทิน (ทางเลือก)
        calendar_snap = None
        cal_ans = input(
            "\n  [เสริม] ลองคลิกเปิด 'ปฏิทินเลือกวัน' บนเบราว์เซอร์ แล้วกด Enter "
            "(หรือพิมพ์ s เพื่อข้าม): "
        ).strip().lower()
        if cal_ans != "s":
            calendar_snap = await dump_dom(page)
            shot_cal = LOGS_DIR / f"inspect-{args.shop}-calendar.png"
            await page.screenshot(path=str(shot_cal), full_page=True)
            print(f"  📸 บันทึกภาพปฏิทิน → {shot_cal.relative_to(ROOT_DIR)}")

        # dedup api calls (keep order)
        seen = set()
        unique_apis = []
        for c in api_calls:
            key = (c["method"], c["url"], c.get("post_data", ""))
            if key not in seen:
                seen.add(key)
                unique_apis.append(c)

        report = {
            "shop": args.shop,
            "inspected_at": datetime.now(TZ_THAI).isoformat(),
            "start_url": url,
            "booking_page": booking_snap,
            "calendar_page": calendar_snap,
            "api_calls": unique_apis,
        }
        out_path = LOGS_DIR / f"inspect-{args.shop}.json"
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

        print("\n" + "=" * 56)
        print(f"  ✅ เก็บข้อมูลเสร็จสิ้น → {out_path.relative_to(ROOT_DIR)}")
        print(f"     URL หน้าจอง : {booking_snap['url']}")
        print(f"     inputs      : {len(booking_snap['inputs'])} รายการ")
        print(f"     buttons     : {len(booking_snap['buttons'])} รายการ")
        print(f"     API calls   : {len(unique_apis)} รายการ")
        print("=" * 56)

        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
