#!/usr/bin/env python3
"""
จองโต๊ะ Ratch Hour — Pre-warm browser, sync server time, ยิงพอดีตอนเปิดจอง
รองรับหลายร้านผ่าน shop profile:  python fast_book.py --shop ratchhour

    python fast_book.py                # default = ratchhour
    python fast_book.py --shop foo     # ใช้ shops/foo.json
    python fast_book.py --dry-run      # ทดสอบ pipeline โดยไม่จองจริง
"""
import argparse
import asyncio
import random
import sys
from datetime import date, datetime, timedelta

from engine import accounts as account_store
from engine.profile import load_profile, TZ_THAI
from engine.logger import get_logger
from engine.session import get_session_file, check_session, renew_session
from engine.drivers import get_driver
from engine import booking

DAYS_TH   = ["จันทร์","อังคาร","พุธ","พฤหัส","ศุกร์","เสาร์","อาทิตย์"]
MONTHS_TH = ["","ม.ค.","ก.พ.","มี.ค.","เม.ย.","พ.ค.","มิ.ย.","ก.ค.","ส.ค.","ก.ย.","ต.ค.","พ.ย.","ธ.ค."]

RANDOM_NAMES = [
    "ภูมิ","กานต์","ณัฐ","ปาย","มิน","เฟิร์น","บิ๊ก","โอ","ต้น","แบงค์",
    "ไอซ์","เนย","ฝน","ปลา","นุ่น","จา","เบล","เมย์","เอิร์น","บีม",
    "แพร","โบ","นก","ป้อม","โต้ง","ดิว","อ้อม","กิ๊ก","ปอ","ออย",
]


def ask(prompt, validator=None, err="") -> str:
    while True:
        v = input(f"  {prompt}: ").strip()
        if not validator or validator(v):
            return v
        print(f"  ⚠️  {err}")


def thai_date(d: date) -> str:
    return f"{DAYS_TH[d.weekday()]}ที่ {d.day} {MONTHS_TH[d.month]} {d.year+543}"


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shop", default="ratchhour", help="shop profile (shops/<name>.json)")
    ap.add_argument("--account", default="default", help="account id (sessions/<shop>/<account>.json)")
    ap.add_argument("--dry-run", action="store_true", help="ทดสอบ pipeline ไม่จองจริง")
    args = ap.parse_args()

    try:
        profile = load_profile(args.shop)
        acc_id = account_store.normalize_account_id(args.account)
    except (FileNotFoundError, ValueError) as e:
        raise SystemExit(str(e))

    acc_meta = account_store.get_account(profile.slug, acc_id)
    if acc_meta is None:
        avail_accs = ", ".join(a["id"] for a in account_store.list_accounts(profile.slug))
        raise SystemExit(f"❌ ไม่พบบัญชี '{acc_id}' ในร้าน {profile.name} — ที่มีอยู่: {avail_accs}")
    acc_label = acc_meta["label"]
    logger  = get_logger(profile.slug)

    logger.info("=" * 50)
    logger.info("   ⚡ %s — Fast Book%s", profile.name, "  [DRY RUN]" if args.dry_run else "")
    logger.info("=" * 50)

    # ── ตรวจ session + login ก่อนกรอกข้อมูล ───────────────────────────────────
    sess_path = get_session_file(profile, acc_id)
    print(f"\n  🔍 ตรวจ session ({sess_path.parent.name}/{sess_path.name} · {acc_label})...", end=" ", flush=True)
    if not await check_session(profile, logger, account_id=acc_id):
        print("❌  ยังไม่ได้ login หรือ session หมดอายุ")
        if input("  login ด้วย LINE ตอนนี้เลยไหม? (y/n): ").strip().lower() not in ("y", "yes"):
            logger.info("  ยกเลิก")
            sys.exit(0)
        await renew_session(profile, logger, account_id=acc_id)
        print("\n  🔍 ตรวจ session ใหม่...", end=" ", flush=True)
        if not await check_session(profile, logger, account_id=acc_id):
            print("❌")
            logger.error("  Login ไม่สำเร็จ")
            sys.exit(1)
    print("✅\n")

    # ── user input ────────────────────────────────────────────────────────────
    name_in = input("  ชื่อผู้จอง (Enter = สุ่ม): ").strip()
    name    = name_in if len(name_in) >= 2 else random.choice(RANDOM_NAMES)
    seats   = int(ask("จำนวนคน (1-30)", lambda v: v.isdigit() and 1 <= int(v) <= 30, "1-30"))

    today = datetime.now(TZ_THAI).date()
    max_days = max(1, profile.select_days)
    print("\n  วันที่ว่าง:")
    dates = []
    for i in range(1, max_days + 1):
        d = today + timedelta(days=i)
        print(f"    {i}) {thai_date(d)}")
        dates.append(d)
    sel      = int(ask(f"เลือกวันที่ (1-{max_days})", lambda v: v.isdigit() and 1 <= int(v) <= max_days, f"1-{max_days}"))
    selected = dates[sel - 1]

    # ── ตัวเลือกเสริมเฉพาะร้าน (เช่น PRAAO: เวลารับโต๊ะ + เลขโต๊ะระบุเอง) ──────
    options = {}
    arrival_plans = profile.raw.get("arrival_plans") or []
    if arrival_plans:
        print("\n  รอบเวลารับโต๊ะ:")
        for idx, ap_item in enumerate(arrival_plans, 1):
            default_tag = " [ค่าเริ่มต้น]" if idx == 1 else ""
            print(f"    {idx}) {ap_item['label']}{default_tag}")
        ap_in = ask(
            f"เลือกเวลารับโต๊ะ (1-{len(arrival_plans)}, Enter = 1)",
            lambda v: v == "" or (v.isdigit() and 1 <= int(v) <= len(arrival_plans)),
            f"1-{len(arrival_plans)} หรือ Enter",
        )
        chosen_ap = arrival_plans[int(ap_in) - 1 if ap_in else 0]
        options["arrival_time"] = chosen_ap["time"]

    if profile.raw.get("seat_rules"):
        seat_in = input("  ระบุเลขโต๊ะเอง (เช่น RR1,RR2 หรือ Enter = อัตโนมัติหน้าเวทีตามจำนวนคน): ").strip()
        if seat_in:
            options["seat_override"] = [s.strip().upper() for s in seat_in.replace(" ", ",").split(",") if s.strip()]
            strict_in = input("  เอาเฉพาะโต๊ะที่ระบุเท่านั้นไหม? (y = หยุดถ้าโดนชิง / Enter = ไหลไปหน้าเวทีอัตโนมัติ): ").strip().lower()
            options["strict_seats"] = strict_in in ("y", "yes")

    phone   = account_store.resolve_phone(profile, acc_meta)
    if not phone:
        phone = ask("เบอร์โทรศัพท์", lambda v: len(v) >= 9, "กรุณาระบุเบอร์โทรศัพท์")
    fire_at = profile.fire_at(selected)
    already_open = datetime.now(TZ_THAI) >= fire_at
    prewarm_at   = fire_at - timedelta(seconds=profile.prewarm_secs)

    rand_tag = " (สุ่ม)" if not name_in or len(name_in) < 2 else ""
    logger.info("\n  บัญชี   : %s (%s)", acc_label, acc_id)
    logger.info("  ชื่อ    : %s%s", name, rand_tag)
    logger.info("  เบอร์   : %s", phone)
    logger.info("  คน     : %s", seats)
    logger.info("  วันที่  : %s", thai_date(selected))
    if options.get("arrival_time"):
        logger.info("  รับโต๊ะ : ไม่เกิน %s น.", options["arrival_time"])
    if options.get("seat_override"):
        logger.info("  โต๊ะ    : %s (ระบุเอง)", ", ".join(options["seat_override"]))
    elif profile.raw.get("seat_rules"):
        logger.info("  โต๊ะ    : อัตโนมัติ (หน้าเวที → ขยายซ้าย/ขวา ตามจำนวนคน)")
    if args.dry_run:
        logger.info("  🧪 DRY RUN — จะไม่รอเวลา/ไม่จองจริง")
    elif already_open:
        logger.info("  🕛 เลยเวลาเปิดจองแล้ว — ยิงทันที")
    else:
        logger.info("  ⏱️  เปิด browser : %s น.", prewarm_at.strftime("%H:%M:%S"))
        logger.info("  🚀 ยิง          : %s น.", fire_at.strftime("%H:%M:%S"))

    if input("\n  ยืนยัน? (y/n): ").strip().lower() not in ("y", "yes"):
        logger.info("  ยกเลิก")
        return

    try:
        driver = get_driver(profile.driver, profile, logger)
    except ValueError as e:
        raise SystemExit(str(e))
    await booking.run(profile, driver, logger,
                      name=name, person=seats, phone=phone,
                      target_date=selected, dry_run=args.dry_run, options=options,
                      account_id=acc_id, account_label=acc_label)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n\n  ยกเลิกโดยผู้ใช้")
