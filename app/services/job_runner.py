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
from engine import telegram
from engine.booking import SiblingWonError
from engine.drivers import get_driver
from engine.logger import get_daily_file_handler
from engine.profile import TZ_THAI, load_profile
from engine.session import get_session_file
from engine.storage import resolve_shop_file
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
        logger_name = f"tabledeck.job.{job_id}"
        logger = logging.getLogger(logger_name)
        logger.setLevel(logging.INFO)
        logger.propagate = False
        for old_h in list(logger.handlers):
            logger.removeHandler(old_h)
        job_log_handler = _JobLogHandler(job_id)
        shared_fh = get_daily_file_handler()
        logger.addHandler(job_log_handler)
        logger.addHandler(shared_fh)

        win_handled = False

        def trigger_post_win(res_data: Dict[str, Any]) -> None:
            nonlocal win_handled
            if win_handled:
                return
            win_handled = True
            job["result"] = res_data
            job["status"] = "success"
            if not dry_run:
                state.save_jobs_to_disk()
                state.broadcast("job_update", state.job_sse_payload(job))
                state.broadcast("history_update", {"items": state.read_history()})

                payment_url = res_data.get("url")
                if payment_url and job.get("auto_open_payment") and not state.server_shutting_down:
                    async def _auto_open(
                        slug_val=profile.slug,
                        url_val=payment_url,
                        oid=res_data.get("order_id"),
                        aid_val=acc_id,
                    ):
                        if state.server_shutting_down:
                            return
                        try:
                            info = await open_payment_window(
                                slug_val, url_val, order_id=oid, account_id=aid_val
                            )
                            if info.get("used_session"):
                                state.append_job_log(
                                    job,
                                    f"💳 เปิดหน้าชำระเงินด้วย Session บัญชี {acc_label} ให้อัตโนมัติแล้ว — สแกนจ่ายได้เลย",
                                )
                            else:
                                state.append_job_log(job, "💳 เปิดหน้าชำระเงินให้อัตโนมัติแล้ว")
                        except Exception as pay_err:
                            state.append_job_log(
                                job,
                                f"⚠️ เปิดหน้าชำระเงินอัตโนมัติไม่สำเร็จ ({pay_err}) — กดปุ่มเปิดหน้าจ่ายเงินด้านบนแทนได้",
                                "WARNING",
                            )

                    state.track_background_task(_auto_open())

                # Send Telegram notification asynchronously so slow Telegram API never blocks payment
                async def _notify_success(res_snap=dict(res_data)):
                    try:
                        await telegram.notify_booking_success(
                            shop_name=profile.name,
                            guest_name=guest_name,
                            person=person,
                            target_date=td,
                            order_id=res_snap.get("order_id"),
                            payment_url=res_snap.get("url"),
                            price=res_snap.get("price"),
                            seats=res_snap.get("seats"),
                            arrival_time=options.get("arrival_time"),
                            ms=res_snap.get("ms"),
                            account_label=acc_label,
                            sibling_note=res_snap.get("sibling_note"),
                        )
                    except Exception:
                        pass

                state.track_background_task(_notify_success())

        def on_event(ev: str, data: Dict[str, Any]):
            if ev == "phase":
                phase = data["phase"]
                job["status"] = phase
                # Skip sync disk write on `shooting` transition to avoid stalling multi-account fire bursts
                if not dry_run and phase != "shooting":
                    state.save_jobs_to_disk()
                state.broadcast("job_update", state.job_sse_payload(job))
            elif ev == "timesync":
                job["server_offset"] = data["offset"]
                if data.get("clock"):
                    job["clock"] = data["clock"]
                state.broadcast("job_update", state.job_sse_payload(job))
            elif ev == "done":
                if dry_run:
                    job["result"] = data["result"]
                    state.broadcast("job_update", state.job_sse_payload(job))
                else:
                    trigger_post_win(data["result"])
            else:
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
                manage_keep_awake=False,
                defer_telegram=True,
            )
            if dry_run:
                job["status"] = "success"
                if res and not job["result"]:
                    job["result"] = res
            else:
                trigger_post_win(res or job.get("result") or {})
        except SiblingWonError as sib_err:
            if not win_handled:
                job["status"] = "cancelled"
                job["error"] = str(sib_err)
                logger.info("🛡️ %s", sib_err)
        except asyncio.CancelledError:
            if win_handled or state.server_shutting_down or job_id in state.editing_job_ids:
                return
            job["status"] = "cancelled"
            job["error"] = "ยกเลิกโดยผู้ใช้"
            logger.info("⏹ ยกเลิกงานจองแล้ว")
        except Exception as e:
            if not win_handled:
                job["status"] = "failed"
                job["error"] = str(e)
                logger.error("❌ %s", e)
                if not dry_run and not state.server_shutting_down:
                    err_text = str(e)
                    async def _notify_fail():
                        try:
                            await telegram.notify_booking_failed(
                                shop_name=profile.name,
                                guest_name=guest_name,
                                person=person,
                                target_date=td,
                                error=err_text,
                                seats=options.get("seat_override"),
                                arrival_time=options.get("arrival_time"),
                                account_label=acc_label,
                            )
                        except Exception:
                            pass
                    state.track_background_task(_notify_fail())
        finally:
            # Clean up per-job logger & handlers (never close shared_fh here)
            logger.removeHandler(job_log_handler)
            logger.removeHandler(shared_fh)
            job_log_handler.close()
            logging.Logger.manager.loggerDict.pop(logger_name, None)

            if state.job_tasks.get(job_id) is asyncio.current_task():
                state.job_tasks.pop(job_id, None)
            if not state.server_shutting_down and job_id not in state.editing_job_ids:
                job["finished_at"] = datetime.now(TZ_THAI).isoformat()
                if not dry_run:
                    state.save_jobs_to_disk()
                state.broadcast("job_update", state.job_sse_payload(job))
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

    # Pre-scan Race Mode groups where a sibling already succeeded before shutdown
    won_groups = {
        raw.get("group_id")
        for raw in items
        if isinstance(raw, dict)
        and raw.get("group_id")
        and not raw.get("dry_run")
        and raw.get("status") == "success"
    }

    for raw in items:
        if not isinstance(raw, dict) or not raw.get("id") or raw.get("dry_run"):
            continue
        job = dict(raw)
        job_id = str(job["id"])
        job["id"] = job_id
        job.setdefault("logs", [])
        job.setdefault("options", {})
        state.jobs[job_id] = job

        orig_status = job.get("status")
        if orig_status not in state.ACTIVE_JOB_STATUSES:
            continue

        changed = True
        try:
            # 1) Race Mode sibling already won before restart -> do NOT restart sibling
            gid = job.get("group_id")
            if gid and gid in won_groups and bool(job.get("stop_siblings_on_win", True)):
                job["status"] = "cancelled"
                job["error"] = "บัญชีอื่นในกลุ่มจองสำเร็จแล้วก่อนปิดเซิร์ฟเวอร์ — ยกเลิกอัตโนมัติ"
                job["finished_at"] = now.isoformat()
                state.append_job_log(job, f"🛡️ {job['error']}")
                continue

            # 2) Never auto-re-fire a job that crashed mid-"shooting" (risk of duplicate booking)
            if orig_status == "shooting":
                job["status"] = "failed"
                job["error"] = "เซิร์ฟเวอร์ปิดลงระหว่างกำลังยิงจอง — กรุณาเช็คประวัติ/LINE ก่อนกดยิงซ้ำเองเพื่อกันจองซ้ำ"
                job["finished_at"] = now.isoformat()
                state.append_job_log(job, f"⚠️ {job['error']}", "WARNING")
                continue

            slug = str(job.get("shop") or "").strip()
            try:
                shop_path = resolve_shop_file(slug)
            except ValueError:
                shop_path = None
            if shop_path is None or not shop_path.exists():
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

            # Validate required fields before starting runner
            if not job.get("name") or not job.get("phone"):
                raise ValueError("ข้อมูลชื่อผู้จองหรือเบอร์โทรไม่ครบในคิวที่บันทึกไว้")
            int(job["person"])

            td = datetime.strptime(job["target_date"], "%Y-%m-%d").date()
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
        except (Exception, SystemExit) as rec_err:
            job["status"] = "failed"
            job["error"] = f"กู้คืนคิวไม่สำเร็จ: {rec_err}"
            job["finished_at"] = now.isoformat()
            state.append_job_log(job, f"❌ {job['error']}", "ERROR")

    if restored_active:
        print(f"TableDeck restored {restored_active} scheduled job(s) from {jfile.name}", flush=True)
    if changed:
        state.save_jobs_to_disk()


def _on_watchdog_session_checked(slug: str, account_id: str, valid: bool, checked_at: str) -> None:
    state.session_cache[state.acct_key(slug, account_id)] = {
        "valid": valid,
        "checked_at": checked_at,
    }
    state.broadcast_shop_session(slug, account_id, reason="watchdog")


def _on_watchdog_job_warning(job: Dict[str, Any], warning: Optional[str], log_msg: str, level: str) -> None:
    jid = job.get("id")
    if not jid or jid not in state.jobs or job.get("status") not in ("queued", "countdown"):
        return
    job["session_warning"] = warning
    state.append_job_log(job, log_msg, level)
    if not job.get("dry_run"):
        state.save_jobs_to_disk()
    state.broadcast("job_update", state.job_sse_payload(job))


session_watchdog = SessionWatchdog(
    get_jobs_fn=lambda: list(state.jobs.values()),
    on_session_checked=_on_watchdog_session_checked,
    on_job_warning=_on_watchdog_job_warning,
)
