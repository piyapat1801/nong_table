# Legacy Scripts (Archived)

โฟลเดอร์นี้เก็บสคริปต์เวอร์ชันต้นแบบ (พ.ค. 2026) ที่ไม่ได้ใช้งานแล้ว เพื่อเก็บประวัติไว้โดยไม่ลบทิ้ง:

- `book.py` — CLI จองรุ่นแรกก่อนแยก `engine/`
- `booking.py` — Playwright DOM booking รุ่นแรก
- `bot.py` — LINE Webhook bot รุ่นแรกที่เรียกใช้ `booking.py`
- `test_prewarm.py` — สคริปต์ทดสอบ pre-warm รุ่นแรก (ปัจจุบันใช้ `python fast_book.py --dry-run` หรือ TableDeck Web UI แทน)

**ระบบปัจจุบันที่ใช้งานจริง:**
- Web Control Room: `python server.py` (หรือดับเบิลคลิก `start-bot.bat`) → `http://127.0.0.1:8787`
- CLI Fast Book: `python fast_book.py --shop <praao|ratchhour> [--account <id>] [--dry-run]`
