#!/usr/bin/env python3
"""
จองโต๊ะ Ratch Hour ผ่าน terminal
รัน: python book.py
"""

import asyncio
import re
import sys
from datetime import datetime, timedelta, date
from booking import book_table, BookingError
from pathlib import Path

SESSION_FILE = Path(__file__).parent / "session.json"

DAYS_TH = ["จันทร์", "อังคาร", "พุธ", "พฤหัส", "ศุกร์", "เสาร์", "อาทิตย์"]
MONTHS_TH = ["", "มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน",
              "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม"]


def ask(prompt: str, validator=None, error_msg: str = "") -> str:
    while True:
        val = input(f"  {prompt}: ").strip()
        if validator is None or validator(val):
            return val
        print(f"  ⚠️  {error_msg}")


def show_available_dates() -> list:
    today = date.today()
    dates = []
    print("\n  วันที่ว่าง (จองล่วงหน้าได้ 7 วัน):")
    for i in range(1, 8):
        d = today + timedelta(days=i)
        label = f"{DAYS_TH[d.weekday()]}ที่ {d.day} {MONTHS_TH[d.month]} {d.year + 543}"
        print(f"    {i}) {label}  ({d.strftime('%Y-%m-%d')})")
        dates.append(d)
    return dates


def format_summary(name, seats, d, phone, note) -> str:
    label = f"{DAYS_TH[d.weekday()]}ที่ {d.day} {MONTHS_TH[d.month]} {d.year + 543}"
    lines = [
        f"  ชื่อ       : {name}",
        f"  จำนวนคน   : {seats} คน",
        f"  วันที่     : {label}",
        f"  เบอร์โทร   : {phone}",
        f"  Note       : {note or '-'}",
        f"  ค่ามัดจำ   : 500 บาท (ชำระหลังจองสำเร็จ)",
    ]
    return "\n".join(lines)


async def main():
    print("=" * 50)
    print("   🍽️  ระบบจองโต๊ะ Ratch Hour")
    print("=" * 50)

    # Check session
    if not SESSION_FILE.exists():
        print("\n⚠️  ยังไม่ได้ login กรุณารัน:")
        print("    python session_setup.py\n")
        sys.exit(1)

    print("\nกรอกข้อมูลการจอง (Ctrl+C เพื่อยกเลิก)\n")

    try:
        # Name
        name = ask(
            "ชื่อผู้จอง",
            lambda v: len(v) >= 2,
            "กรุณาใส่ชื่ออย่างน้อย 2 ตัวอักษร",
        )

        # Seats
        seats_str = ask(
            "จำนวนคน (1-30)",
            lambda v: v.isdigit() and 1 <= int(v) <= 30,
            "กรุณาใส่จำนวนคน 1-30",
        )
        seats = int(seats_str)

        # Date
        dates = show_available_dates()
        day_choice = ask(
            "เลือกวันที่ (1-7)",
            lambda v: v.isdigit() and 1 <= int(v) <= 7,
            "กรุณาเลือก 1-7",
        )
        selected_date = dates[int(day_choice) - 1]

        # Phone
        phone = ask(
            "เบอร์โทรศัพท์ (0XXXXXXXXX)",
            lambda v: re.match(r"^0\d{8,9}$", v.replace("-", "").replace(" ", "")),
            "กรุณาใส่เบอร์ให้ถูกต้อง เช่น 0812345678",
        )
        phone = phone.replace("-", "").replace(" ", "")

        # Note
        note = input("  Note เพิ่มเติม (กด Enter ข้ามได้): ").strip()

        # Summary
        print("\n" + "-" * 50)
        print("  📋 สรุปการจอง:")
        print(format_summary(name, seats, selected_date, phone, note))
        print("-" * 50)

        confirm = input("\n  ยืนยันการจอง? (y/n): ").strip().lower()
        if confirm not in ("y", "yes", "ย", "ใช่"):
            print("\n  ❌ ยกเลิกแล้ว")
            return

        print("\n  ⏳ กำลังจองโต๊ะ กรุณารอสักครู่...")

        result = await book_table(
            name=name,
            seats=seats,
            date=selected_date.strftime("%Y-%m-%d"),
            phone=phone,
            note=note,
        )

        print("\n" + "=" * 50)
        if result["success"]:
            print(f"  ✅ จองสำเร็จ!")
            if result.get("payment_url"):
                print(f"\n  💳 ลิงก์ชำระเงินมัดจำ 500 บาท:")
                print(f"  {result['payment_url']}")
            else:
                print(f"  {result['message']}")
        else:
            print(f"  ❌ {result['message']}")
        print("=" * 50)

    except KeyboardInterrupt:
        print("\n\n  ยกเลิกแล้ว")
    except BookingError as e:
        print(f"\n  ❌ เกิดข้อผิดพลาด: {e}")
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
