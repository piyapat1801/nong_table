"""Booking job queue routes (list, create, batch, edit, retry, cancel, delete)."""
import random
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException

from app import state
from app.schemas import CreateBatchJobRequest, CreateJobRequest, EditJobRequest
from app.services.job_runner import (
    build_job_record,
    session_watchdog,
    start_job_runner,
    validate_target_date,
)
from engine import accounts as account_store
from engine.profile import TZ_THAI
from engine.session import get_session_file

router = APIRouter()


@router.get("/api/jobs")
async def api_list_jobs():
    ordered = sorted(state.jobs.values(), key=lambda j: j["created_at"], reverse=True)
    return {"jobs": [state.job_summary(j) for j in ordered]}


@router.post("/api/jobs")
async def api_create_job(body: CreateJobRequest):
    safe_slug = state.require_shop_exists(body.shop)
    profile = state.load_shop_profile(safe_slug)
    acc_id = state.parse_account_id(body.account_id)
    acc_meta = account_store.get_account(profile.slug, acc_id)
    if not acc_meta:
        raise HTTPException(404, f"ไม่พบบัญชี '{acc_id}' ในร้าน {profile.name}")

    sess = get_session_file(profile, acc_id)
    if not sess.exists():
        raise HTTPException(400, f"ยังไม่ได้ Login ร้าน {profile.name} ({acc_meta['label']}) กรุณากด Login LINE ก่อน")

    td = validate_target_date(body.target_date)
    guest_name = body.name.strip() if len(body.name.strip()) >= 2 else random.choice(state.RANDOM_NAMES)
    phone = account_store.resolve_phone(profile, acc_meta, body.phone)
    if not phone:
        raise HTTPException(400, "กรุณาระบุเบอร์โทรศัพท์")

    options: Dict[str, Any] = {}
    if body.arrival_time:
        options["arrival_time"] = body.arrival_time
    if body.seat_override:
        options["seat_override"] = [s.strip().upper() for s in body.seat_override if s.strip()]
    if body.strict_seats and options.get("seat_override"):
        options["strict_seats"] = True

    job = build_job_record(
        profile,
        account_id=acc_id,
        account_label=acc_meta["label"],
        guest_name=guest_name,
        person=body.person,
        phone=phone,
        target_date_str=body.target_date,
        td=td,
        dry_run=body.dry_run,
        auto_open_payment=body.auto_open_payment,
        options=options,
        group_id=None,
        stop_siblings_on_win=body.stop_siblings_on_win,
    )
    state.jobs[job["id"]] = job
    if not body.dry_run:
        state.save_jobs_to_disk()
    state.broadcast("job_update", state.job_sse_payload(job))
    start_job_runner(job["id"])
    return state.job_summary(job)


@router.post("/api/jobs/batch")
async def api_create_batch_jobs(body: CreateBatchJobRequest):
    safe_slug = state.require_shop_exists(body.shop)
    profile = state.load_shop_profile(safe_slug)

    unique_acc_ids: List[str] = []
    for raw_aid in body.account_ids:
        aid = state.parse_account_id(raw_aid)
        if aid not in unique_acc_ids:
            unique_acc_ids.append(aid)
    if not unique_acc_ids:
        raise HTTPException(400, "กรุณาเลือกบัญชีอย่างน้อย 1 บัญชี")

    acc_metas: List[Dict[str, Any]] = []
    for aid in unique_acc_ids:
        meta = account_store.get_account(profile.slug, aid)
        if not meta:
            raise HTTPException(404, f"ไม่พบบัญชี '{aid}' ในร้าน {profile.name}")
        sess = get_session_file(profile, aid)
        if not sess.exists():
            raise HTTPException(400, f"บัญชี '{meta['label']}' ของร้าน {profile.name} ยังไม่ได้ Login LINE")
        acc_metas.append(meta)

    td = validate_target_date(body.target_date)

    raw_name = body.name.strip()
    if len(raw_name) >= 2:
        names = [raw_name for _ in acc_metas]
    else:
        names = account_store.pick_distinct_random_names(state.RANDOM_NAMES, len(acc_metas))

    shop_default_phone = (profile.defaults.get("phone") or "").strip()
    explicit_phone = (body.phone or "").strip()
    override_phone = (
        explicit_phone
        if (len(acc_metas) == 1 or (explicit_phone and explicit_phone != shop_default_phone))
        else None
    )
    resolved_phones: List[str] = []
    for meta in acc_metas:
        ph = account_store.resolve_phone(profile, meta, override_phone)
        if not ph:
            raise HTTPException(400, f"กรุณาระบุเบอร์โทรศัพท์สำหรับบัญชี '{meta['label']}'")
        resolved_phones.append(ph)

    options: Dict[str, Any] = {}
    if body.arrival_time:
        options["arrival_time"] = body.arrival_time
    if body.seat_override:
        options["seat_override"] = [s.strip().upper() for s in body.seat_override if s.strip()]
    if body.strict_seats and options.get("seat_override"):
        options["strict_seats"] = True

    group_id = f"grp_{uuid.uuid4().hex[:8]}" if len(acc_metas) >= 2 else None
    created_jobs: List[Dict[str, Any]] = []
    for meta, gname, ph in zip(acc_metas, names, resolved_phones):
        job = build_job_record(
            profile,
            account_id=meta["id"],
            account_label=meta["label"],
            guest_name=gname,
            person=body.person,
            phone=ph,
            target_date_str=body.target_date,
            td=td,
            dry_run=body.dry_run,
            auto_open_payment=body.auto_open_payment,
            options=dict(options),
            group_id=group_id,
            stop_siblings_on_win=body.stop_siblings_on_win,
        )
        state.jobs[job["id"]] = job
        created_jobs.append(job)

    if not body.dry_run:
        state.save_jobs_to_disk()
    for job in created_jobs:
        state.broadcast("job_update", state.job_sse_payload(job))
        start_job_runner(job["id"])

    return {"group_id": group_id, "jobs": [state.job_summary(j) for j in created_jobs]}


@router.patch("/api/jobs/{job_id}")
async def api_edit_job(job_id: str, body: EditJobRequest):
    async with state.get_lock(state.job_locks, job_id):
        job = state.jobs.get(job_id)
        if not job:
            raise HTTPException(404, "ไม่พบงานจองนี้")
        if job.get("status") not in ("queued", "countdown"):
            raise HTTPException(400, "แก้ไขได้เฉพาะงานที่กำลังรอเวลาเปิดจอง (queued/countdown) เท่านั้น")

        profile = state.load_shop_profile(job["shop"])

        new_acc_id = state.parse_account_id(body.account_id or job.get("account_id"))
        acc_meta = account_store.get_account(profile.slug, new_acc_id)
        if not acc_meta:
            raise HTTPException(404, f"ไม่พบบัญชี '{new_acc_id}' ในร้าน {profile.name}")
        if not get_session_file(profile, new_acc_id).exists():
            raise HTTPException(400, f"บัญชี '{acc_meta['label']}' ยังไม่ได้ Login LINE")

        old_date_str = job["target_date"]
        new_date_str = body.target_date if body.target_date is not None else old_date_str
        td = validate_target_date(new_date_str)

        new_name = job["name"]
        if body.name is not None:
            cleaned_name = body.name.strip()
            new_name = cleaned_name if len(cleaned_name) >= 2 else random.choice(state.RANDOM_NAMES)

        new_person = body.person if body.person is not None else int(job["person"])
        new_phone = body.phone.strip() if body.phone is not None else job["phone"]
        if not new_phone:
            raise HTTPException(400, "กรุณาระบุเบอร์โทรศัพท์")

        new_options = dict(job.get("options") or {})
        if body.arrival_time is not None:
            if body.arrival_time.strip():
                new_options["arrival_time"] = body.arrival_time.strip()
            else:
                new_options.pop("arrival_time", None)
        if body.seat_override is not None:
            cleaned_seats = [s.strip().upper() for s in body.seat_override if s.strip()]
            if cleaned_seats:
                new_options["seat_override"] = cleaned_seats
            else:
                new_options.pop("seat_override", None)
                new_options.pop("strict_seats", None)
        if body.strict_seats is not None:
            if body.strict_seats and new_options.get("seat_override"):
                new_options["strict_seats"] = True
            else:
                new_options.pop("strict_seats", None)

        state.editing_job_ids.add(job_id)
        try:
            old_task = state.job_tasks.get(job_id)
            if old_task and not old_task.done():
                old_task.cancel()
                try:
                    await old_task
                except BaseException:
                    pass

            # Re-verify job still exists & wasn't terminated before cancellation took effect
            if job_id not in state.jobs:
                raise HTTPException(404, "งานจองนี้ถูกลบระหว่างแก้ไข")
            if job.get("status") not in ("queued", "countdown"):
                raise HTTPException(409, "งานเริ่มทำงานหรือจบไปแล้วระหว่างกำลังแก้ไข")

            fire_at = profile.fire_at(td)
            prewarm_at = fire_at - timedelta(seconds=profile.prewarm_secs)
            already_open = datetime.now(TZ_THAI) >= fire_at

            if new_date_str != old_date_str and job.get("group_id"):
                job["group_id"] = None

            job["account_id"] = new_acc_id
            job["account_label"] = acc_meta["label"]
            job["name"] = new_name
            job["person"] = new_person
            job["phone"] = new_phone
            job["target_date"] = new_date_str
            job["target_date_label"] = state.thai_full(td)
            job["options"] = new_options
            if body.auto_open_payment is not None:
                job["auto_open_payment"] = body.auto_open_payment
            job["fire_at"] = fire_at.isoformat()
            job["prewarm_at"] = prewarm_at.isoformat()
            job["already_open"] = already_open
            job["status"] = "queued"
            job["session_warning"] = None
            session_watchdog.clear_job(job_id)
            state.append_job_log(
                job,
                f"✏️ แก้ไขคิวจองแล้ว ({acc_meta['label']} · {new_name} · {new_person} คน · {new_date_str}) — ตั้งเวลาใหม่เรียบร้อย",
            )
            if not job.get("dry_run"):
                state.save_jobs_to_disk()
            state.broadcast("job_update", state.job_sse_payload(job))
        finally:
            state.editing_job_ids.discard(job_id)

        start_job_runner(job_id)
        return state.job_summary(job)


@router.post("/api/jobs/{job_id}/retry")
async def api_retry_job(job_id: str):
    src = state.jobs.get(job_id)
    if not src:
        raise HTTPException(404, "ไม่พบงานจองนี้")
    if src.get("status") in state.ACTIVE_JOB_STATUSES:
        raise HTTPException(400, "งานนี้กำลังทำงานอยู่แล้ว")

    opts = src.get("options") or {}
    req = CreateJobRequest(
        shop=src["shop"],
        account_id=src.get("account_id"),
        name=src.get("name", ""),
        person=int(src.get("person", 4)),
        phone=src.get("phone"),
        target_date=src["target_date"],
        dry_run=bool(src.get("dry_run", False)),
        arrival_time=opts.get("arrival_time"),
        seat_override=opts.get("seat_override"),
        strict_seats=bool(opts.get("strict_seats", False)),
        auto_open_payment=bool(src.get("auto_open_payment", True)),
        stop_siblings_on_win=bool(src.get("stop_siblings_on_win", True)),
    )
    return await api_create_job(req)


@router.post("/api/jobs/{job_id}/cancel")
async def api_cancel_job(job_id: str):
    async with state.get_lock(state.job_locks, job_id):
        job = state.jobs.get(job_id)
        if not job:
            raise HTTPException(404, "ไม่พบงานจองนี้")
        t = state.job_tasks.get(job_id)
        if t and not t.done():
            t.cancel()
            try:
                await t
            except BaseException:
                pass
            return {"cancelled": True, "status": job.get("status")}
        return {"cancelled": False, "status": job.get("status")}


@router.delete("/api/jobs/{job_id}")
async def api_delete_job(job_id: str):
    async with state.get_lock(state.job_locks, job_id):
        if job_id in state.editing_job_ids:
            raise HTTPException(400, "งานนี้กำลังถูกแก้ไข กรุณารอสักครู่")
        t = state.job_tasks.get(job_id)
        if t and not t.done():
            raise HTTPException(400, "กรุณากดยกเลิกงานก่อนลบ")
        removed = state.jobs.pop(job_id, None)
        session_watchdog.clear_job(job_id)
        if removed and not removed.get("dry_run"):
            state.save_jobs_to_disk()
        state.sync_keep_awake()
        state.broadcast("job_deleted", {"job_id": job_id})
    lock = state.job_locks.get(job_id)
    if lock is not None and not lock.locked() and job_id not in state.jobs:
        state.job_locks.pop(job_id, None)
    return {"deleted": True}
