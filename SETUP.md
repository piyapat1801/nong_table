# 🚀 ขั้นตอนติดตั้งบนเครื่องใหม่ (Quick Start)

ทำตามลำดับนี้หลังแตก zip — ใช้เวลา ~5 นาที

---

## 0. ข้อกำหนดเบื้องต้น

- **Python 3.9 ขึ้นไป** (เช็ค: `python3 --version`)
- เชื่อมต่ออินเทอร์เน็ต
- มีบัญชี LINE ที่ใช้ login ratchhour.com

---

## 1. แตกไฟล์ + เข้าโฟลเดอร์

```bash
unzip ratchhour-bot.zip
cd ratchhour-bot
```

## 2. ติดตั้ง dependencies

```bash
pip install -r requirements.txt
python -m playwright install chromium
```

> ⏳ `playwright install` ดาวน์โหลด Chromium ~140MB ครั้งแรกครั้งเดียว
> ถ้า timeout ให้รันซ้ำได้ มันโหลดต่อจากเดิม

## 3. Login บันทึก session (สำคัญ — ต้องทำ)

```bash
python session_setup.py
```

- เบราว์เซอร์เปิดขึ้นมา → **Login ด้วย LINE**
- เมื่อเห็นหน้าจองโต๊ะแล้ว → กลับมากด **Enter** ใน terminal
- บันทึกเป็น `session.json` อัตโนมัติ

> ❓ **ทำไมต้อง login ใหม่?** session.json เครื่องเก่าไม่ได้อยู่ใน zip (เป็น credentials)
> และ cookie `cf_clearance` ผูกกับ IP เดิม ย้ายเครื่องใช้ต่อไม่ได้อยู่แล้ว

## 4. ทดสอบว่าพร้อม (ไม่จองจริง)

```bash
python fast_book.py --dry-run
```

ตอบ input: ชื่อ (Enter) → จำนวนคน → วันที่ → ยืนยัน (y)
ถ้าขึ้น **`✅ DRY RUN ผ่าน — pipeline พร้อม`** = ใช้งานได้เลย

---

## 5. ใช้งานจริง

```bash
python fast_book.py
```

ถาม: ชื่อผู้จอง (Enter = สุ่ม) → จำนวนคน → วันที่ (1-7) → ยืนยัน
แล้วโปรแกรมรอถึง 12:00 เอง ทิ้งไว้ได้เลย

**ตัวอย่าง:** อยากได้โต๊ะวันเสาร์ → รันวันเสาร์ก่อนหน้า (7 วันก่อน) ก่อนเที่ยง แล้วทิ้งไว้

---

## ⚠️ สิ่งที่ต้องรู้

| เรื่อง | รายละเอียด |
|--------|-----------|
| ต้องรันใน **terminal จริง** | input() ต้องการ TTY — รันผ่าน pipe หรือ `!` จะ error `EOFError` |
| session อยู่ได้ ~13 วัน | หมดแล้ว `fast_book.py` จะถาม login ให้เองในรันเดียว |
| เปลี่ยนเบอร์โทร | แก้ `shops/ratchhour.json` → `defaults.phone` |
| ปรับจำนวนยิงขนาน / margin | แก้ `shops/ratchhour.json` → `parallel_shots`, `timing.fire_margin_ms` |
| ค่ามัดจำ 500 บาท | ต้องโอนภายใน 15 นาทีหลังได้ลิงก์ชำระ |

---

## 📁 ไฟล์ที่ "ไม่ได้" อยู่ใน zip (สร้างใหม่อัตโนมัติ)

| ไฟล์ | สร้างเมื่อ |
|------|----------|
| `session.json` | รัน `session_setup.py` (ขั้นตอน 3) |
| `captured_request.json` | **ไม่จำเป็น** — tablePlan ดึงสดอัตโนมัติ (เป็นแค่ fallback) |
| `booking_history.json` | สร้างเองหลังจองสำเร็จครั้งแรก |
| `logs/` | สร้างเองตอนรัน |

---

## เอกสารเพิ่มเติม

- **README.md** — คู่มือใช้งานเต็ม + troubleshooting
- **ARCHITECTURE.md** — โครงสร้างโค้ด สำหรับแก้/ต่อยอด
