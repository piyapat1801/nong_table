"""Booking job lifecycle runner, multi-account race coordinator, restore, and watchdog."""
import asyncio
import json
import logging
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Dict, Optional

from fastapi import HTTPException

from app import state
from app.services.payment_manager import open_payment_window
from engine import accounts as account_store
from engine import booking as booking_engine
from engine.booking import SiblingWonError
from engine.drivers import get_driver
from engine.logger import get_logger
from engine.profile import SHOPS_DIR, TZ_THAI, load_profile
from engine.session import get_session_file
from engine.watchdog import SessionWatchdog


class _JobLogHandler(logging.Handler):
    def __init__(self, job_id: str):
        super().__init__()
        self.job_id = job_id

    def emit(self, record: logging.LogRecord) -> None:
        job = state.jobs.get(self.job_id)
        if not job:
            return
        msg = self.format(record).strip()
        if not msg:
            return
        line = {
            "ts": datetime.now(TZ_THAI).strftime("%H:%M:%S"),
            "level": record.levelname,
            "msg": msg,
        }
        job["logs"].append(line)
        if len(job["logs"]) > 250:
            job["logs"] = job["logs"][-250:]
        state.broadcast("job_log", {"job_id": self.job_id, "line": line})


def validate_target_date(date_str: str) -> date:
    try:
        td = datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(400, "รูปแบบวันที่ต้องเป็น YYYY-MM-DD")
    today = datetime.now(TZ_THAI).date()
    if td < today:
        raise HTTPException(400, "ไม่สามารถเลือกวันที่ผ่านมาแล้วได้")
    if td > today + timedelta(days=state.MAX_ADVANCE_BOOKING_DAYS):
        raise HTTPException(400, f"เลือกวันล่วงหน้าได้สูงสุด {state.MAX_ADVANCE_BOOKING_DAYS} วัน")
    return td


def build_job_record(
    profile,
    *,
    account_id: str,
    account_label: str,
    guest_name: str,
    person: int,
    phone: str,
    target_date_str: str,
    td: date,
    dry_run: bool,
    auto_open_payment: bool,
    options: Dict[str, Any],
    group_id: Optional[str] = None,
    stop_siblings_on_win: bool = True,
) -> Dict[str, Any]:
    fire_at = profile.fire_at(td)
    prewarm_at = fire_at - timedelta(seconds=profile.prewarm_secs)
    already_open = datetime.now(TZ_THAI) >= fire_at
    job_id = uuid.uuid4().hex[:10]
    return {
        "id": job_id,
        "shop": profile.slug,
        "shop_name": profile.name,
        "account_id": account_id,
        "account_label": account_label,
        "group_id": group_id,
        "stop_siblings_on_win": stop_siblings_on_win,
        "name": guest_name,
        "person": person,
        "phone": phone,
        "target_date": target_date_str,
        "target_date_label": state.thai_full(td),
        "dry_run": dry_run,
        "auto_open_payment": auto_open_payment,
        "options": options,
        "status": "queued",
        "fire_at": fire_at.isoformat(),
        "prewarm_at": prewarm_at.isoformat(),
        "already_open": already_open,
        "restored": False,
        "session_warning": None,
        "server_offset": None,
        "clock": None,
        "created_at": datetime.now(TZ_THAI).isoformat(),
        "finished_at": None,
        "result": None,
        "error": None,
        "logs": [],
    }


def start_job_runner(job_id: str) -> None:
    job = state.jobs[job_id]
    profile = load_profile(job["shop"])
    td = datetime.strptime(job["target_date"], "%Y-%m-%d").date()
    guest_name = job["name"]
    person = int(job["person"])
    phone = job["phone"]
    dry_run = bool(job.get("dry_run", False))
    options = dict(job.get("options") or {})
    acc_id = account_store.normalize_account_id(job.get("account_id"))
    acc_meta = account_store.get_account(profile.slug, acc_id)
    acc_label = job.get("account_label") or (acc_meta["label"] if acc_meta else acc_id)
    group_id = job.get("group_id")
    stop_siblings = bool(job.get("stop_siblings_on_win", True))

    win_event: Optional[asyncio.Event] = None
    if group_id and stop_siblings:
        win_event = state.group_win_events.get(group_id)
        if win_event is None:
            win_event = asyncio.Event()
            state.group_win_events[group_id] = win_event

    async def runner():
        logger = logging.getLogger(f"tabledeck.job.{job_id}")
        logger.setLevel(logging.INFO)
        logger.handlers.clear()
        logger.propagate = False
        logger.addHandler(_JobLogHandler(job_id))
        file_logger = get_logger(profile.slug)
        for h in file_logger.handlers:
            if isinstance(h, logging.FileHandler):
                logger.addHandler(h)

        def on_event(ev: str, data: Dict[str, Any]):
            if ev == "phase":
                job["status"] = data["phase"]
                if not dry_run:
                    state.save_jobs_to_disk()
            elif ev == "timesync":
                job["server_offset"] = data["offset"]
                if data.get("clock"):
                    job["clock"] = data["clock"]
            elif ev == "done":
                job["result"] = data["result"]
            state.broadcast("job_update", state.job_sse_payload(job))

        def on_win_signal() -> Optional[str]:
            if win_event is not None and not win_event.is_set():
                win_event.set()
                logger.info("  🛡️ บัญชีนี้จองติดแล้ว — ส่งสัญญาณหยุด retry บัญชีอื่นในกลุ่ม")
                return "สั่งหยุด retry ของบัญชีอื่นในกลุ่มเรียบร้อย"
            return None

        try:
            driver = get_driver(profile.driver, profile, logger)
            res = await booking_engine.run(
                profile,
                driver,
                logger,
                name=guest_name,
                person=person,
                phone=phone,
                target_date=td,
                dry_run=dry_run,
                options=options,
                on_event=on_event,
                account_id=acc_id,
                account_label=acc_label,
                cancel_retries_event=win_event,
                on_win_signal=on_win_signal if (win_event is not None and not dry_run) else None,
            )
            job["status"] = "success"
            if res and not job["result"]:
                job["result"] = res
            payment_url = (job.get("result") or {}).get("url")
            if not dry_run and payment_url and job.get("auto_open_payment"):
                async def _auto_open(
                    slug_val=profile.slug,
                    url_val=payment_url,
                    oid=(job.get("result") or {}).get("order_id"),
                    aid_val=acc_id,
                ):
                    try:
                        info = await open_payment_window(
                            slug_val, url_val, order_id=oid, account_id=aid_val
                        )
                        if info.get("used_session"):
                            logger.info(
                                "💳 เปิดหน้าชำระเงินด้วย Session บัญชี %s ให้อัตโนมัติแล้ว — สแกนจ่ายได้เลย",
                                acc_label,
                            )
                        else:
                            logger.info("💳 เปิดหน้าชำระเงินให้อัตโนมัติแล้ว")
                    except Exception as pay_err:
                        logger.warning(
                            "⚠️ เปิดหน้าชำระเงินอัตโนมัติไม่สำเร็จ (%s) — กดปุ่มเปิดหน้าจ่ายเงินด้านบนแทนได้",
                            pay_err,
                        )

                asyncio.create_task(_auto_open())
        except SiblingWonError as sib_err:
            job["status"] = "cancelled"
            job["error"] = str(sib_err)
            logger.info("🛡️ %s", sib_err)
        except asyncio.CancelledError:
            if state.server_shutting_down or job_id in state.editing_job_ids:
                return
            job["status"] = "cancelled"
            job["error"] = "ยกเลิกโดยผู้ใช้"
            logger.info("⏹ ยกเลิกงานจองแล้ว")
        except Exception as e:
            job["status"] = "failed"
            job["error"] = str(e)
            logger.error("❌ %s", e)
        finally:
            if state.job_tasks.get(job_id) is asyncio.current_task():
                state.job_tasks.pop(job_id, None)
            if not state.server_shutting_down and job_id not in state.editing_job_ids:
                job["finished_at"] = datetime.now(TZ_THAI).isoformat()
                if not dry_run:
                    state.save_jobs_to_disk()
                state.broadcast("job_update", state.job_sse_payload(job))
                if job["status"] == "success" and not dry_run:
                    state.broadcast("history_update", {"items": state.read_history()})
                if group_id:
                    still_active = any(
                        j.get("group_id") == group_id and j.get("status") in state.ACTIVE_JOB_STATUSES
                        for j in state.jobs.values()
                    )
                    if not still_active:
                        state.group_win_events.pop(group_id, None)
                state.sync_keep_awake()

    state.job_tasks[job_id] = asyncio.create_task(runner())
    state.sync_keep_awake()


def restore_jobs_from_disk() -> None:
    jfile = state.get_jobs_file()
    if not jfile.exists():
        return
    try:
        items = json.loads(jfile.read_text(encoding="utf-8"))
        if not isinstance(items, list):
            return
    except Exception as e:
        print(f"[WARN] Failed to load {jfile.name}: {e}", flush=True)
        return

    now = datetime.now(TZ_THAI)
    restored_active = 0
    changed = False

    for raw in items:
        if not isinstance(raw, dict) or not raw.get("id") or raw.get("dry_run"):
            continue
        job = dict(raw)
        job_id = job["id"]
        job.setdefault("logs", [])
        job.setdefault("options", {})
        state.jobs[job_id] = job

        if job.get("status") not in state.ACTIVE_JOB_STATUSES:
            continue

        changed = True
        slug = job.get("shop", "")
        if not (SHOPS_DIR / f"{slug}.json").exists():
            job["status"] = "failed"
            job["error"] = f"ไม่พบร้าน '{slug}' หลังเปิดเซิร์ฟเวอร์ใหม่"
            job["finished_at"] = now.isoformat()
            state.append_job_log(job, f"❌ {job['error']}", "ERROR")
            continue

        profile = load_profile(slug)
        acc_id = account_store.normalize_account_id(job.get("account_id"))
        acc_meta = account_store.get_account(slug, acc_id)
        job["account_id"] = acc_id
        job["account_label"] = job.get("account_label") or (acc_meta["label"] if acc_meta else acc_id)
        sess = get_session_file(profile, acc_id)
        if not sess.exists():
            job["status"] = "failed"
            job["error"] = f"ไม่พบ Session Login ร้าน {profile.name} ({job['account_label']}) หลังเปิดเซิร์ฟเวอร์ใหม่"
            job["finished_at"] = now.isoformat()
            state.append_job_log(job, f"❌ {job['error']}", "ERROR")
            continue

        try:
            td = datetime.strptime(job["target_date"], "%Y-%m-%d").date()
        except Exception:
            job["status"] = "failed"
            job["error"] = "รูปแบบวันที่ในคิวไม่ถูกต้อง"
            job["finished_at"] = now.isoformat()
            continue

        fire_at = profile.fire_at(td)
        prewarm_at = fire_at - timedelta(seconds=profile.prewarm_secs)
        job["fire_at"] = fire_at.isoformat()
        job["prewarm_at"] = prewarm_at.isoformat()

        overdue_secs = (now - fire_at).total_seconds()
        if overdue_secs < 0:
            job["status"] = "countdown"
            job["already_open"] = False
            job["restored"] = True
            state.append_job_log(
                job,
                f"♻️ กู้คืนคิวจองจากไฟล์หลังเปิดเซิร์ฟเวอร์ใหม่ — รอเปิดจอง {fire_at.strftime('%d/%m/%Y %H:%M')} น.",
            )
            start_job_runner(job_id)
            restored_active += 1
        elif now.date() <= td and overdue_secs <= 120:
            job["status"] = "queued"
            job["already_open"] = True
            job["restored"] = True
            state.append_job_log(
                job,
                f"♻️ กู้คืนคิวจอง (เลยเวลาเปิด {int(overdue_secs)} วิ) — กำลังยิงจองต่อทันที",
            )
            start_job_runner(job_id)
            restored_active += 1
        else:
            job["status"] = "failed"
            job["error"] = (
                f"เลยเวลาเปิดจองระหว่างที่ปิดเซิร์ฟเวอร์ "
                f"(เปิดจอง {fire_at.strftime('%d/%m/%Y %H:%M')} น.)"
            )
            job["finished_at"] = now.isoformat()
            state.append_job_log(job, f"⚠️ {job['error']}", "WARNING")

    if restored_active:
        print(f"TableDeck restored {restored_active} scheduled job(s) from {jfile.name}", flush=True)
    if changed:
        state.save_jobs_to_disk()


def _on_watchdog_session_checked(slug: str, account_id: str, valid: bool, checked_at: str) -> None:
    state.session_cache[state.acct_key(slug, account_id)] = {
        "valid": valid,
        "checked_at": checked_at,
    }
    state.broadcast_shop_session(slug, account_id)


def _on_watchdog_job_warning(job: Dict[str, Any], warning: Optional[str], log_msg: str, level: str) -> None:
    job["session_warning"] = warning
    state.append_job_log(job, log_msg, level)
    if not job.get("dry_run"):
        state.save_jobs_to_disk()
    state.broadcast("job_update", state.job_sse_payload(job))


session_watchdog = SessionWatchdog(
    get_jobs_fn=lambda: state.jobs.values(),
    on_session_checked=_on_watchdog_session_checked,
    on_job_warning=_on_watchdog_job_warning,
)
