"""
One-time setup: opens a shop's booking page in a visible browser,
lets you log in with LINE, then saves the session to sessions/<shop>.json.

Run:
    python session_setup.py --shop ratchhour
    python session_setup.py --shop praao --url https://praao-ratchayothin.com/
"""

import argparse
import asyncio
import json
from playwright.async_api import async_playwright

from engine.profile import load_profile, SHOPS_DIR
from engine.session import get_session_file, ROOT_DIR


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shop", default="ratchhour", help="ชื่อร้าน (บันทึกที่ sessions/<shop>.json)")
    ap.add_argument("--url", default="", help="URL เริ่มต้น (ถ้ายังไม่มีไฟล์ shops/<shop>.json)")
    args = ap.parse_args()

    url = args.url.strip()
    if not url:
        if (SHOPS_DIR / f"{args.shop}.json").exists():
            url = load_profile(args.shop).booking_url
        else:
            raise SystemExit(f"❌ ไม่พบ shops/{args.shop}.json — กรุณาระบุ --url ด้วย")

    sess_path = get_session_file(args.shop, for_write=True)

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=False,
            args=["--start-maximized"],
        )
        context = await browser.new_context(
            viewport={"width": 430, "height": 932},
        )
        page = await context.new_page()

        print("เปิดเบราว์เซอร์แล้ว...")
        print(f"กำลังไปที่: {url}")
        await page.goto(url)

        print("\n" + "="*50)
        print(f"ร้าน: {args.shop}")
        print("กรุณาเข้าสู่ระบบด้วย LINE ในเบราว์เซอร์ที่เปิดขึ้น")
        print("เมื่อล็อกอินสำเร็จและเห็นหน้าจองโต๊ะแล้ว กด Enter ที่นี่")
        print("="*50 + "\n")
        input("กด Enter เมื่อล็อกอินสำเร็จแล้ว...")

        storage = await context.storage_state()
        sess_path.write_text(json.dumps(storage, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nบันทึก session แล้วที่: {sess_path.relative_to(ROOT_DIR)}")

        await browser.close()
        print("เสร็จสิ้น!")


if __name__ == "__main__":
    asyncio.run(main())
