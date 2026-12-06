# Architecture — TableDeck / ratchhour-bot

เอกสารอธิบายโครงสร้างระบบปัจจุบันทั้งหมดของ **TableDeck Control Room** (`server.py` + `app/` + `web/`) และ **Booking Engine** (`engine/` + `shops/`)

---

## ภาพรวม Layering

```
web/ (React + Vite + Tailwind)           fast_book.py (CLI)
   │  REST + SSE (127.0.0.1:8787)           │  --shop / --account / --dry-run
   ▼                                        │
server.py  (thin entrypoint)                │
   └──► app/                                │
        ├── main.py          FastAPI factory, lifespan, CORS, SPA serving
        ├── state.py         shared runtime state, locks, SSE broadcaster, serializers
        ├── schemas.py       Pydantic request models
        ├── routes/          events, shops, accounts, jobs, presets, history, payments, telegram
        └── services/        job_runner, login_manager, payment_manager
               │                            │
               └────────────┬───────────────┘
                            ▼
                        engine/
        ├── booking.py       orchestrator: countdown → prewarm → edge-sync → spin → shoot → retry
        ├── timesync.py      Edge-Detection HTTP Date Probing + RTT Lead + keep-alive ping
        ├── accounts.py      multi-account storage (sessions/<shop>/<acc>.json) + auto-migration
        ├── session.py       per-account session check & LINE login
        ├── presets.py       server-side booking presets (presets.json)
        ├── power.py         Windows Keep-Awake (SetThreadExecutionState)
        ├── watchdog.py      pre-fire T-30m / T-10m session check + dedupe + Telegram alert
        ├── telegram.py      one-way Telegram notifications (success/failure/session-expired)
        ├── profile.py       โหลด config ร้านจาก shops/<slug>.json
        ├── logger.py        stdout + daily file logger (logs/book-YYYYMMDD.log)
        └── drivers/         base.py, praao.py, ratchhour.py
```

**หลักการแยกชั้น:**
- `engine/` = core booking logic ที่ใช้ร่วมกันทั้ง Web UI และ CLI
- `engine/drivers/` = พฤติกรรมเฉพาะร้าน (`praao.py`, `ratchhour.py`)
- `shops/*.json` = config เฉพาะร้าน (timing, selectors, defaults, seat_rules, arrival_plans)
- `app/` = Web API layer (routes, services, SSE state) แยกโมดูลชัดเจน โดยมี `server.py` เป็น thin entrypoint
- `web/` = React + TypeScript + Tailwind SPA ที่ build ไปที่ `web/dist/` และ serve โดย FastAPI
- `legacy/` = สคริปต์รุ่นต้นแบบที่เก็บถาวรไว้ (`book.py`, `booking.py`, `bot.py`, `test_prewarm.py`)

---

## โมดูลสำคัญ

### 1. Multi-Account & Sessions (`engine/accounts.py`, `engine/session.py`)
- แยกเก็บต่อร้านและบัญชีใน `sessions/<shop>/<account_id>.json` พร้อม metadata ใน `sessions/<shop>/accounts.json` (`id`, `label`, `default_phone`, `created_at`)
- **Non-destructive Auto-Migration:** ถ้ามีไฟล์เดิม `sessions/<shop>.json` (หรือ `session.json` ของ `ratchhour`) จะคัดลอกไปเป็นบัญชี `default` อัตโนมัติโดยไม่ลบไฟล์ต้นฉบับ
- **Multi-Account Batch (`POST /api/jobs/batch`):**
  - สุ่มชื่อผู้จองไม่ซ้ำกันอัตโนมัติในกลุ่มเมื่อผู้ใช้เว้นชื่อว่าง
  - เลือกเบอร์โทรตามลำดับความสำคัญ: เบอร์ที่ override > `account.default_phone` > `shop.defaults.phone`
  - รองรับ **Race Mode** (`stop_siblings_on_win=True` — ส่งสัญญาณ `asyncio.Event` หยุด retry ของบัญชีอื่นทันทีเมื่อมีบัญชีจองติด) และ **Independent Mode** (`stop_siblings_on_win=False` — ยิงอิสระสำหรับจองหลายโต๊ะ)
  - หน้าต่างชำระเงิน (`app/services/payment_manager.py`) โหลด session ของ **บัญชีที่จองติด** เสมอ

### 2. High-Precision Booking Engine (`engine/booking.py`, `engine/timesync.py`)
- **Edge-Detection Clock Sync (`timesync.py`):** จับขอบวินาทีที่ HTTP `Date` header เปลี่ยน (`T → T+1`) ผ่าน browser HTTP/2 socket เดียวกับตอนยิงจริง บีบความคลาดเคลื่อนเหลือระดับ ~±15–35ms พร้อมวัด median RTT สำหรับชดเชยเวลาเดินทางขาไป (`RTT Lead`)
- **Pre-fire Sequence:**
  1. Countdown (พร้อม Windows Keep-Awake)
  2. Launch headless Chromium + asset blocker (บล็อกรูป/ฟอนต์/tracker)
  3. `driver.prepare_form` + initial edge-sync
  4. `high_res_timer()` (`timeBeginPeriod(1)` บน Windows) → re-sync ที่ `T − resync_before_secs` → keep-alive ping ที่ `T − 2s` → sub-ms spin-wait จนถึงจังหวะยิง
  5. Staggered burst shoot + retry loop (ตรวจ `cancel_retries_event` ก่อน retry รอบถัดไป)
  6. สำเร็จ → บันทึก `booking_history.json` พร้อม telemetry (`account_id`, `account_label`, `ms`, `fire_jitter_ms`, `clock`, `telemetry`) + ส่ง Telegram alert + auto-open หน้าต่างชำระเงิน

### 3. Drivers (`engine/drivers/`)
- **`ratchhour.py`:** pre-fetch `tablePlan` ผ่าน tRPC, zero-sleep date picker, parallel form fill, duplicate-safe staggered shoot
- **`praao.py`:** live seatmap API, กฎคำนวณที่นั่ง (`seats_capacity`), Smart Conflict Cascade (`rank_seat_candidates`), direct `holdSeats` sniper + heartbeat + visible browser handoff (ใช้ session ของ `account_id` ที่รัน)

### 4. Reliability & Proactive Alerts (`engine/power.py`, `engine/watchdog.py`, `engine/telegram.py`)
- **`KeepAwakeManager` (`engine/power.py`):** reference-counted `SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)` กัน Windows เข้า Sleep ระหว่างมีคิวรอข้ามคืน (ปล่อยให้จอดับได้ตามปกติ) และคืนค่าอัตโนมัติเมื่อไม่มีคิวหรือปิดเซิร์ฟเวอร์
- **`SessionWatchdog` (`engine/watchdog.py`):** ตรวจเช็ค Session ของคิวที่อยู่ในสถานะ `countdown` อัตโนมัติที่จุด **T − 30 นาที** และ **T − 10 นาที** (dedupe การเช็คคู่ `(shop, account_id)` ภายใน 5 นาที) — ถ้าพบว่าหมดอายุจะติด warning badge บน UI + แจ้งเตือนด่วนเข้า Telegram โดย **ไม่ยกเลิกคิว** เพื่อให้ผู้ใช้กด Login ใหม่ทันก่อน Pre-warm
- **`engine/telegram.py`:** แจ้งเตือน one-way พร้อม inline payment button, ชื่อบัญชี, ผลสรุปกลุ่ม และแจ้งเตือน Session หมดอายุ (ตั้ง `TABLEDECK_DISABLE_TELEGRAM=1` ระหว่างรันเทสต์)

### 5. Frontend Architecture (`web/src/`)
- `hooks/useSseSync.ts` — SSE live subscription + auto-reconnect resync
- `hooks/usePraaoSeatMap.ts` — AbortController + 300ms person debounce + sequence guard
- `components/TopHeader.tsx` — Header, ICT clock, SSE & Keep-Awake badges, Telegram button, action buttons
- `components/BookingComposer.tsx` — Multi-account chips + Race/Independent toggle, Date Strip + 90-day calendar, form controls
- `components/PresetBar.tsx` — Server-side Presets (`presets.json`) save/apply/delete
- `components/AccountManagerDialog.tsx` — CRUD บัญชี, Login LINE และเช็ค Session แยกบัญชี/ทั้งหมด
- `components/JobQueuePanel.tsx` & `components/JobEditDialog.tsx` — Live queue, in-place modal edit (`queued`/`countdown`), Retry/Clone, Live Log console
- `components/HistoryView.tsx` — ค้นหา/กรองตามร้านและบัญชี, แสดง Telemetry ย้อนหลัง, ปุ่ม Rebook และเปิดหน้าชำระเงินด้วย Session ของบัญชีนั้น

---

## การ Build & ทดสอบ

```powershell
# 1. Build Frontend (TypeScript check + Vite bundle)
cd web
npm run build
cd ..

# 2. รัน Unit Tests ทั้งหมด (รวดเร็ว < 1 วินาที, แยกไฟล์ temp ไม่กระทบข้อมูลจริง)
.\.venv\Scripts\python.exe -m unittest discover -s tests\unit -v

# 3. รัน Full Playwright E2E Suite (Desktop + Mobile, ไม่จองจริง, คืนค่า config เดิมเสมอ)
$env:TABLEDECK_DISABLE_TELEGRAM = "1"
.\.venv\Scripts\python.exe tests\e2e_tabledeck.py

# 4. รัน Dry Run ผ่าน CLI
.\.venv\Scripts\python.exe fast_book.py --shop praao --account default --dry-run
```
