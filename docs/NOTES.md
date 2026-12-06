# Ratch Hour Bot — Notes & Next Steps

## สถาปัตยกรรม

```
session.json          ← Playwright cookies (LINE auth + Cloudflare cf_clearance)
captured_request.json ← tablePlan ID + tRPC payload ตัวอย่าง

fast_book.py
  ├── prepare_form()  ← โหลดหน้า, เลือกวันที่, กรอก form, pre-click CAPTCHA
  ├── shoot()         ← รอปุ่ม enable → fetch() tRPC ตรงๆ
  └── main()          ← รับ input, นอนรอ, เรียก prepare_form + shoot
```

## Flow การทำงาน

```
ก่อน 12:00 (90 วินาที):
  เปิด Chromium headless
  → โหลด ratchhour.com/services/tables/order
  → เลือกวันที่ใน react-day-picker
  → กรอกชื่อ / จำนวนคน / เบอร์
  → คลิก "จองโต๊ะล่วงหน้า"   ← CAPTCHA solve ที่นี่
  → รอ section:not(.hidden) โชว์

12:00:00.000 (busy-wait ด้วย asyncio.sleep(0.001)):
  รอ button:has-text("ยืนยันการจองที่นั่ง"):not([disabled])
  → fetch() POST /api/trpc/table.createTableOrder?batch=1
  → parse response → แสดง Order ID + ลิงก์ชำระ

Fallback (ถ้า pre-click ก่อน 12:00 ไม่ได้ผล):
  shoot() จะคลิก "จองโต๊ะล่วงหน้า" เองตอน 12:00 แล้วรอ section → ยิง
```

## tRPC Endpoint

```
POST https://ratchhour.com/api/trpc/table.createTableOrder?batch=1
Content-Type: application/json

{
  "0": {
    "json": {
      "tablePlan": "cmdfx9z2p00rpjxgw6fkdb11f",  ← static CUID (ไม่ค่อยเปลี่ยน)
      "date": "2026-05-22T12:00:00.000Z",          ← UTC (ไทย -7h)
      "name": "...",
      "person": 2,
      "contactPhone": "0956354614",
      "note": null,
      "categorySelections": []
    },
    "meta": { "values": { "date": ["Date"] } }
  }
}
```

**สำคัญ:** ต้องยิงจาก browser context ที่มี `cf_clearance` cookie ถึงจะผ่าน Cloudflare  
Direct httpx/requests → 403 เสมอ

## สิ่งที่ทำแล้ว

- [x] Login + save session (`session_setup.py`)
- [x] Intercept tRPC payload (`intercept_request.py`)
- [x] Fast book with pre-warm (`fast_book.py`)
- [x] 2-path: fast (pre-click ก่อน 12:00) + fallback (คลิกตอน 12:00)
- [x] สุ่มชื่อ / hard-code เบอร์
- [x] Test script ไม่จองจริง (`test_prewarm.py`)
- [x] README + docs

## ต่อยอดได้

### ความเร็ว
- [ ] วัดเวลาจริงตอน 12:00:00 — บันทึกว่า request ออกที่กี่ ms หลัง 12:00
- [ ] ลอง `page.evaluate()` inject fetch() ก่อน button enable เลย แล้วดูว่าเซิร์ฟเวอร์ reject ด้วย error อะไร (อาจได้เร็วขึ้น)

### Multi-account
- [ ] รัน 2 process พร้อมกัน คนละ `session.json` (เช่น `session_a.json`, `session_b.json`)
- [ ] แก้ `SESSION_FILE` เป็น argument: `python fast_book.py --session session_a.json`

### Notification
- [ ] ส่ง LINE Notify เมื่อจองสำเร็จ/ล้มเหลว (token ขอได้ที่ notify.line.me)
- [ ] แจ้งลิงก์ชำระเงินผ่าน LINE ทันที

### Reliability
- [ ] ถ้า session หมดอายุ ให้แจ้งเตือนล่วงหน้าแทนที่จะรู้ตอนยิงแล้ว fail
- [ ] ตรวจ session ก่อนนอนรอ แทนที่จะตรวจตอนถึงเวลา

## ปัญหาที่เคยเจอ

| ปัญหา | สาเหตุ | แก้ยังไง |
|-------|--------|---------|
| `wait_until="networkidle"` timeout | หน้ามี polling | เปลี่ยนเป็น `domcontentloaded` |
| Calendar ไม่พบ | ใช้ selector ผิด | ใช้ `button.rdp-button_reset:not([disabled])` |
| CAPTCHA error | ยิง fetch โดยไม่ผ่าน UI | ต้องคลิก "จองโต๊ะล่วงหน้า" ก่อน |
| รอผิดวัน | คำนวณ `fire_at` ผิด | `target_date - 7 days` คือวันเปิดจอง |
| 403 direct API | Cloudflare บล็อก | ต้องใช้ browser context เท่านั้น |

## Session หมดอายุ

```bash
python session_setup.py
# เบราว์เซอร์เปิด → Login LINE → กด Enter
```

tablePlan ID เปลี่ยนเมื่อร้านแก้ time slot:
```bash
python intercept_request.py
# จองจริง 1 ครั้ง → capture ใหม่
```
