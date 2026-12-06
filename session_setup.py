"""
One-time setup: opens a shop's booking page in a visible browser,
lets you log in with LINE, then saves the session to sessions/<shop>/<account>.json.

Run:
    python session_setup.py --shop ratchhour
    python session_setup.py --shop praao --account default
    python session_setup.py --shop praao --url https://praao-ratchayothin.com/
"""

import argparse
import asyncio
from playwright.async_api import async_playwright

from engine import accounts as account_store
from engine.profile import load_profile
from engine.session import get_session_file, ROOT_DIR
from engine.storage import resolve_shop_file, validate_shop_slug, write_json_atomic


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shop", default="ratchhour", help="ชื่อร้าน (บันทึกที่ sessions/<shop>/<account>.json)")
    ap.add_argument("--account", default="default", help="รหัสบัญชี (default = บัญชีหลัก)")
    ap.add_argument("--url", default="", help="URL เริ่มต้น (ถ้ายังไม่มีไฟล์ shops/<shop>.json)")
    args = ap.parse_args()

    try:
        shop_slug = validate_shop_slug(args.shop)
        acc_id = account_store.normalize_account_id(args.account)
    except ValueError as e:
        raise SystemExit(f"❌ {e}")

    profile = None
    shop_file = resolve_shop_file(shop_slug)
    if shop_file.exists():
        try:
            profile = load_profile(shop_slug)
        except (FileNotFoundError, ValueError) as e:
            raise SystemExit(str(e))

    url = args.url.strip() or (profile.booking_url if profile else "")
    if not url:
        raise SystemExit(f"❌ ไม่พบ shops/{shop_slug}.json — กรุณาระบุ --url ด้วย")

    sess_path = get_session_file(shop_slug, acc_id, for_write=True)

    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=False,
            args=["--start-maximized"],
        )
        try:
            ctx_kwargs = {"viewport": {"width": 430, "height": 932}}
            if profile and profile.user_agent:
                ctx_kwargs["user_agent"] = profile.user_agent
            context = await browser.new_context(**ctx_kwargs)
            page = await context.new_page()

            print("เปิดเบราว์เซอร์แล้ว...")
            print(f"กำลังไปที่: {url}")
            await page.goto(url)

            print("\n" + "=" * 50)
            print(f"ร้าน: {shop_slug} (บัญชี: {acc_id})")
            print("กรุณาเข้าสู่ระบบด้วย LINE ในเบราว์เซอร์ที่เปิดขึ้น")
            print("เมื่อล็อกอินสำเร็จและเห็นหน้าจองโต๊ะแล้ว กด Enter ที่นี่")
            print("=" * 50 + "\n")
            await asyncio.to_thread(input, "กด Enter เมื่อล็อกอินสำเร็จแล้ว...")

            storage = await context.storage_state()
            write_json_atomic(sess_path, storage, trailing_newline=False)
            try:
                display_path = sess_path.relative_to(ROOT_DIR)
            except ValueError:
                display_path = sess_path
            print(f"\nบันทึก session แล้วที่: {display_path}")
        finally:
            await browser.close()
        print("เสร็จสิ้น!")


if __name__ == "__main__":
    asyncio.run(main())
