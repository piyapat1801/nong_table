# Ratch Hour Bot

Bot จองโต๊ะร้าน [Ratch Hour](https://ratchhour.com) อัตโนมัติ — sync เวลา server แล้วยิง request พอดีตอนเปิดจอง (12:00:00.000 น.)

ออกแบบเป็น **config-driven engine** รองรับหลายร้านผ่าน shop profile — เพิ่มร้านใหม่ = เพิ่มไฟล์ JSON + driver โดยไม่ต้องแก้ engine

> 🚀 **เพิ่งย้ายเครื่อง / ติดตั้งครั้งแรก?** อ่าน [SETUP.md](SETUP.md) — ขั้นตอนทีละสเต็ป

---

## วิธีทำงาน (โดยสรุป)

ร้านเปิดรับจองทุกวันเวลา **12:00 น.** ล่วงหน้าสูงสุด **7 วัน**
Bot pre-warm browser ก่อน 90 วินาที กรอก form ให้เสร็จ แล้วยิง request พอดีเวลาเพื่อแข่งกับคนอื่น

```
ก่อน 12:00   →  เปิด browser + sync เวลา server + กรอก form + คลิก "จองโต๊ะล่วงหน้า" (CAPTCHA/PoW solve)
12:00:00.000 →  busy-wait ตามเวลา server → ยิง fetch() ขนาน 3 อัน → เอาอันแรกที่สำเร็จ
```

---

## ติดตั้ง

```bash
pip install -r requirements.txt
python -m playwright install chromium
```

ต้องใช้ **Python 3.9+** (โค้ดเลี่ยง syntax 3.10 เช่น `str | None` ไว้แล้ว)

---

## ขั้นตอนใช้งาน

### 1. Login บันทึก session (ครั้งแรก / เมื่อ session หมด)

```bash
python session_setup.py
```

เบราว์เซอร์เปิดขึ้น → Login ด้วย LINE → กด Enter ใน terminal → บันทึกเป็น `session.json`

> 💡 ไม่ต้องรันแยกก็ได้ — `fast_book.py` ตรวจ session อัตโนมัติ ถ้าหมดอายุจะถาม login ให้เลยในรันเดียว

### 2. จองโต๊ะ

```bash
python fast_book.py                # ร้าน ratchhour (default)
python fast_book.py --dry-run      # ทดสอบ pipeline ทั้งหมดโดยไม่จองจริง
python fast_book.py --shop foo     # ร้านอื่น (ต้องมี shops/foo.json + driver)
```

โปรแกรมจะถาม: ชื่อผู้จอง (Enter = สุ่ม) → จำนวนคน → วันที่ (1-7) → ยืนยัน
จากนั้นรอถึงเวลา แล้วยิงเอง

**ตัวอย่าง:** อยากจองวันเสาร์ที่ 23 → รัน script วันเสาร์ที่ 16 ก่อน 12:00 แล้วทิ้งไว้

### 3. (ทางเลือก) ดัก tablePlan ID ใหม่

ปกติ **ไม่จำเป็น** — `fast_book.py` ดึง tablePlan ID สดจากหน้าเว็บทุกครั้งอยู่แล้ว
`captured_request.json` เป็นแค่ fallback หากหน้าเว็บเปลี่ยน structure จน detect ไม่ได้

```bash
python intercept_request.py        # จองจริง 1 ครั้งเพื่อ capture payload
```

---

## โครงสร้างโปรเจกต์

```
ratchhour-bot/
├── fast_book.py              # 🎯 ตัวหลัก — thin CLI (--shop / --dry-run)
├── engine/                   # core engine (ใช้ได้ทุกร้าน)
│   ├── profile.py            #   Profile dataclass + loader
│   ├── logger.py             #   console + logs/book-YYYYMMDD.log
│   ├── timesync.py           #   วัด offset เวลา server
│   ├── session.py            #   ตรวจ + renew session
│   ├── booking.py            #   orchestrator (countdown→prewarm→shoot→retry)
│   └── drivers/
│       ├── base.py           #   Driver ABC (สัญญากลาง)
│       ├── ratchhour.py      #   flow เฉพาะ Ratch Hour
│       └── __init__.py       #   registry get_driver()
├── shops/
│   └── ratchhour.json        # ⚙️ config ทั้งหมดที่ต่างต่อร้าน
├── logs/                     # log ย้อนหลัง (debug)
│
├── session_setup.py          # login LINE บันทึก session (standalone)
├── intercept_request.py      # ดัก payload (fallback, ไม่จำเป็นปกติ)
├── bot.py                    # LINE webhook server (FastAPI) — แยกต่างหาก
│
├── session.json              # 🔒 cookies (ห้าม commit / ไม่อยู่ใน zip)
├── captured_request.json     # 🔒 payload cache (ห้าม commit)
└── booking_history.json      # ประวัติการจองที่สำเร็จ
```

รายละเอียดสถาปัตยกรรม → [ARCHITECTURE.md](ARCHITECTURE.md)

---

## Shop Profile (`shops/ratchhour.json`)

config ทั้งหมดที่ต่างกันต่อร้านอยู่ในไฟล์เดียว:

| key | ความหมาย |
|-----|----------|
| `driver` | ชื่อ flow ที่ใช้ (map ใน `engine/drivers/__init__.py`) |
| `booking_url` / `trpc_url` | URL หน้าจอง / endpoint สร้าง order |
| `timing.open_hour` | ชั่วโมงที่เปิดจอง (12 = เที่ยง) |
| `timing.advance_days` | จองล่วงหน้าได้กี่วัน (7) |
| `timing.prewarm_secs` | เปิด browser ล่วงหน้ากี่วินาที (90) |
| `timing.fire_margin_ms` | ยิงช้ากว่าเวลาเปิดกี่ ms กัน reject (50) |
| `selectors.*` | CSS selector ของ field/ปุ่ม/ปฏิทิน |
| `payload.date_time_suffix` | suffix เวลาใน payload (`T12:00:00.000Z`) |
| `payload.extra` | field เพิ่มใน payload (`categorySelections`) |
| `defaults.phone` | เบอร์ที่ใช้จอง |
| `parallel_shots` | ยิงขนานกี่ request พร้อมกัน (3) |
| `max_retries` | retry กี่ครั้งถ้าพลาด (3) |

### เพิ่มร้านใหม่

1. สร้าง `shops/<ชื่อร้าน>.json` (copy จาก ratchhour.json แล้วแก้ค่า)
2. ถ้า flow เหมือน Ratch Hour (tRPC + react-day-picker + checkbox) → ตั้ง `"driver": "ratchhour"` ใช้ได้เลย
3. ถ้า flow ต่าง → เขียน driver ใหม่ subclass `BookingDriver` ใน `engine/drivers/` แล้ว register ใน `__init__.py`
4. รัน `python fast_book.py --shop <ชื่อร้าน>`

> ⚠️ profile ครอบ **data** (URL/selector/timing) — ส่วน **flow** (กดปฏิทิน, แก้ PoW) อยู่ใน driver
> ร้านที่กลไกจองต่างกันมากต้องเขียน driver ใหม่ ไม่ใช่แค่แก้ JSON

---

## สิ่งที่ปรับปรุงแล้ว (เทียบเวอร์ชันแรก)

| หมวด | รายละเอียด |
|------|-----------|
| **Auto tablePlan** | ดึง tablePlan ID สดจาก checkbox บนหน้าทุกครั้ง — ไม่ต้องแก้ cache เอง |
| **Server-time sync** | วัด offset จาก HTTP `Date` header (5 sample, median + RTT) → busy-wait ตามเวลา server + margin |
| **Parallel shoot** | ยิง 3 fetch ขนาน เอาอันแรกที่สำเร็จ + เตือนถ้ามี booking ซ้ำ |
| **Assert วันที่** | ถ้าหาเดือน/ปีเป้าหมายในปฏิทินไม่เจอ → หยุด ไม่จองมั่ว (กัน silent-wrong-date) |
| **Smart retry** | retry แต่ละครั้ง reload + re-warm ใหม่ (CAPTCHA/PoW token เป็น single-use) |
| **Auto-renew session** | ตรวจ session ก่อนรอ ถ้าหมด → login ใหม่ได้ในรันเดียว |
| **Anti-detect** | `--disable-blink-features=AutomationControlled` |
| **Logging** | log ลง `logs/book-YYYYMMDD.log` พร้อม timestamp + DEBUG |
| **History** | บันทึกการจองสำเร็จลง `booking_history.json` |
| **Config-driven** | refactor เป็น package + shop profile รองรับหลายร้าน |

---

## ข้อจำกัดที่ควรรู้

- **ความแม่นของเวลา**: `Date` header ละเอียดแค่ 1 วินาที → offset แม่นระดับ ~sub-second (ดีกว่านาฬิกาดิบ แต่ไม่ใช่ ms-perfect) ถ้าต้องการแม่นกว่านี้ต้องหา endpoint ที่คืนเวลา server เป็น ms
- **margin 50ms**: ตั้งใจยิงช้ากว่าเวลาเปิดนิดเดียว กัน server reject เพราะยิงก่อนเวลา ปรับได้ใน profile
- **parallel shoot**: ถ้า server ไม่ dedup อาจได้ booking ซ้ำ — โปรแกรมเตือนใน log ให้เช็ค
- **session ข้ามเครื่อง**: cookie `cf_clearance` มักผูกกับ IP — ย้ายเครื่องแล้ว session.json เดิมอาจใช้ไม่ได้ ให้รัน `session_setup.py` ใหม่
- ค่ามัดจำ 500 บาท ต้องโอนภายใน 15 นาทีหลังได้ลิงก์ชำระ

---

## Troubleshooting

| อาการ | สาเหตุ / วิธีแก้ |
|-------|----------------|
| `Executable doesn't exist ...chromium` | รัน `python -m playwright install chromium` |
| `session หมดอายุ` | โปรแกรมจะถาม login ให้ — ตอบ y หรือรัน `session_setup.py` |
| `ไม่พบ tablePlan` | หน้าเว็บเปลี่ยน structure — รัน `intercept_request.py` อัปเดต fallback |
| `หาเดือน ... ไม่เจอ` | วันที่เลือกไกลเกินช่วงที่ร้านเปิดจอง (assert กันจองผิดวัน) |
| `EOFError: EOF when reading a line` | รันผ่าน pipe/`!` ที่ไม่มี TTY — ต้องรันใน terminal จริง |
| ยิงแล้วได้ `กรุณายืนยัน CAPTCHA` | retry จะ re-warm ให้เอง; ถ้ายังพลาดทุกครั้งแปลว่า pre-click ไม่ทำงาน เช็ค selector `submit_advance` |

---

## ไฟล์ LINE Bot (`bot.py`)

แยกต่างหากจาก `fast_book.py` — เป็น webhook server (FastAPI) รับคำสั่งจองผ่าน LINE
ยังไม่ได้ refactor เข้า engine ใหม่ (ใช้ logic เดิมของตัวเอง)
