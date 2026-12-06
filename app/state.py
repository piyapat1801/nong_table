"""Shared runtime state, SSE broadcaster, serializers, and persistence helpers."""
import asyncio
import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from fastapi import HTTPException

from engine import accounts as account_store
from engine.booking import get_history_file
from engine.power import KeepAwakeManager
from engine.profile import SHOPS_DIR, TZ_THAI, load_profile
from engine.session import ROOT_DIR, get_session_file

WEB_DIST = ROOT_DIR / "web" / "dist"
LOGS_DIR = ROOT_DIR / "logs"
FLOOR_CACHE = LOGS_DIR / "praao-floor-cache.png"
ACTIVE_JOB_STATUSES = {"queued", "countdown", "prewarming", "waiting_fire", "shooting"}
MAX_ADVANCE_BOOKING_DAYS = 90
MAX_PERSISTED_JOBS = 50

DAYS_TH = ["จ.", "อ.", "พ.", "พฤ.", "ศ.", "ส.", "อา."]
DAYS_FULL_TH = ["จันทร์", "อังคาร", "พุธ", "พฤหัส", "ศุกร์", "เสาร์", "อาทิตย์"]
MONTHS_TH = [
    "", "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
    "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.",
]
RANDOM_NAMES = [
    "ภูมิ", "กานต์", "ณัฐ", "ปาย", "มิน", "เฟิร์น", "บิ๊ก", "โอ", "ต้น", "แบงค์",
    "ไอซ์", "เนย", "ฝน", "ปลา", "นุ่น", "จา", "เบล", "เมย์", "เอิร์น", "บีม",
    "แพร", "โบ", "นก", "ป้อม", "โต้ง", "ดิว", "อ้อม", "กิ๊ก", "ปอ", "ออย",
]


def get_jobs_file() -> Path:
    override = os.environ.get("TABLEDECK_JOBS_FILE", "").strip()
    if override:
        return Path(override)
    return ROOT_DIR / "scheduled_jobs.json"


# ── In-memory runtime state ──────────────────────────────────────────────────
sse_subscribers: Set[asyncio.Queue] = set()
session_cache: Dict[str, Dict[str, Any]] = {}   # "slug:account_id" -> {valid, checked_at}
active_logins: Dict[str, Dict[str, Any]] = {}   # "slug:account_id" -> {pw, browser, ctx, page, task}
login_locks: Dict[str, asyncio.Lock] = {}       # "slug:account_id" -> per-account login lock
active_payments: Dict[str, Dict[str, Any]] = {} # key -> {pw, browser, ctx, page, shop, url}
payment_locks: Dict[str, asyncio.Lock] = {}     # key -> per-url open/close lock
jobs: Dict[str, Dict[str, Any]] = {}            # job_id -> dict
job_tasks: Dict[str, asyncio.Task] = {}         # job_id -> asyncio.Task
group_win_events: Dict[str, asyncio.Event] = {} # group_id -> asyncio.Event
editing_job_ids: Set[str] = set()               # job_ids temporarily paused during in-place edit
seatmap_cache: Dict[str, Dict[str, Any]] = {}   # date_str -> {ts, state, fetched_at}
seatmap_locks: Dict[str, asyncio.Lock] = {}     # date_str -> single-flight Playwright lock
floor_image_lock: Optional[asyncio.Lock] = None
server_shutting_down: bool = False
keep_awake_mgr = KeepAwakeManager()


def get_lock(store: Dict[str, asyncio.Lock], key: str) -> asyncio.Lock:
    lock = store.get(key)
    if lock is None:
        lock = asyncio.Lock()
        store[key] = lock
    return lock


def get_floor_lock() -> asyncio.Lock:
    global floor_image_lock
    if floor_image_lock is None:
        floor_image_lock = asyncio.Lock()
    return floor_image_lock


def acct_key(slug: str, account_id: Optional[str] = None) -> str:
    acc = account_store.normalize_account_id(account_id)
    return f"{slug}:{acc}"


def broadcast(event: str, data: Any) -> None:
    payload = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
    dead = []
    for q in list(sse_subscribers):
        try:
            q.put_nowait(payload)
        except asyncio.QueueFull:
            dead.append(q)
    for q in dead:
        sse_subscribers.discard(q)


def thai_short(d: date) -> str:
    return f"{DAYS_TH[d.weekday()]} {d.day} {MONTHS_TH[d.month]}"


def thai_full(d: date) -> str:
    return f"{DAYS_FULL_TH[d.weekday()]}ที่ {d.day} {MONTHS_TH[d.month]} {d.year + 543}"


def list_shop_slugs() -> List[str]:
    slugs = sorted(p.stem for p in SHOPS_DIR.glob("*.json"))
    order = {"ratchhour": 0, "praao": 1}
    return sorted(slugs, key=lambda s: (order.get(s, 99), s))


def require_shop_exists(slug: str) -> None:
    if not (SHOPS_DIR / f"{slug}.json").exists():
        raise HTTPException(404, f"ไม่พบร้าน '{slug}'")


def serialize_account(profile, acc_meta: Dict[str, Any]) -> Dict[str, Any]:
    acc_id = acc_meta["id"]
    sess = get_session_file(profile, acc_id)
    sess_exists = sess.exists()
    sess_mtime = (
        datetime.fromtimestamp(sess.stat().st_mtime, tz=TZ_THAI).isoformat()
        if sess_exists else None
    )
    key = acct_key(profile.slug, acc_id)
    cached = session_cache.get(key, {})
    rel_file = f"{profile.slug}/{sess.name}" if sess.parent.name == profile.slug else sess.name
    return {
        "id": acc_id,
        "label": acc_meta["label"],
        "default_phone": acc_meta.get("default_phone", ""),
        "created_at": acc_meta.get("created_at"),
        "session": {
            "exists": sess_exists,
            "file": rel_file,
            "updated_at": sess_mtime,
            "valid": cached.get("valid"),
            "checked_at": cached.get("checked_at"),
            "login_active": key in active_logins,
        },
    }


def serialize_shop(slug: str) -> Dict[str, Any]:
    profile = load_profile(slug)
    raw_accounts = account_store.list_accounts(slug)
    accounts = [serialize_account(profile, a) for a in raw_accounts]
    default_acc = next(
        (a for a in accounts if a["id"] == account_store.DEFAULT_ACCOUNT_ID),
        accounts[0],
    )
    now = datetime.now(TZ_THAI)
    today = now.date()

    dates = []
    for i in range(1, max(1, profile.select_days) + 1):
        d = today + timedelta(days=i)
        fa = profile.fire_at(d)
        is_wknd = d.weekday() in (4, 5)
        sr = profile.raw.get("seat_rules") or {}
        max_tbl = (
            sr.get("max_tables_weekend", 3) if is_wknd else sr.get("max_tables_weekday", 5)
        ) if sr else None
        dates.append({
            "date": d.strftime("%Y-%m-%d"),
            "day": d.day,
            "weekday": DAYS_TH[d.weekday()],
            "month": MONTHS_TH[d.month],
            "short_label": thai_short(d),
            "full_label": thai_full(d),
            "fire_at": fa.isoformat(),
            "already_open": now >= fa,
            "is_weekend": is_wknd,
            "max_tables": max_tbl,
        })

    return {
        "slug": slug,
        "name": profile.name,
        "driver": profile.driver,
        "booking_url": profile.booking_url,
        "timing": {
            "open_hour": profile.open_hour,
            "open_minute": profile.open_minute,
            "advance_days": profile.advance_days,
            "select_days": profile.select_days,
            "prewarm_secs": profile.prewarm_secs,
            "fire_margin_ms": profile.fire_margin_ms,
            "rtt_lead": profile.rtt_lead,
            "resync_before_secs": profile.resync_before_secs,
            "block_assets": profile.block_assets,
            "burst_offsets_ms": profile.burst_offsets_ms,
        },
        "defaults": profile.defaults,
        "parallel_shots": profile.parallel_shots,
        "max_retries": profile.max_retries,
        "has_seatmap": bool(profile.raw.get("seat_rules")),
        "arrival_plans": profile.raw.get("arrival_plans") or [],
        "seat_rules": profile.raw.get("seat_rules"),
        "session": default_acc["session"],
        "accounts": accounts,
        "has_any_session": any(a["session"]["exists"] for a in accounts),
        "dates": dates,
    }


def broadcast_shop_session(slug: str, account_id: str) -> Dict[str, Any]:
    shop_data = serialize_shop(slug)
    acc_obj = next((a for a in shop_data["accounts"] if a["id"] == account_id), None)
    sess_obj = acc_obj["session"] if acc_obj else shop_data["session"]
    broadcast("session_update", {
        "slug": slug,
        "account_id": account_id,
        "session": shop_data["session"],
        "account_session": sess_obj,
        "accounts": shop_data["accounts"],
        "has_any_session": shop_data["has_any_session"],
    })
    return sess_obj


def sync_keep_awake() -> bool:
    active_cnt = sum(
        1 for j in jobs.values()
        if not j.get("dry_run") and j.get("status") in ACTIVE_JOB_STATUSES
    )
    was_active = keep_awake_mgr.active
    now_active = keep_awake_mgr.sync_active_jobs(active_cnt)
    if now_active != was_active:
        broadcast("power_update", {"keep_awake_active": now_active})
    return now_active


def job_summary(job: Dict[str, Any]) -> Dict[str, Any]:
    return dict(job)


def job_sse_payload(job: Dict[str, Any]) -> Dict[str, Any]:
    """Slim SSE job_update payload without re-sending up to 250 log lines on every tick."""
    out = {k: v for k, v in job.items() if k != "logs"}
    out["log_count"] = len(job.get("logs") or [])
    return out


def save_jobs_to_disk() -> None:
    """Persist non-dry-run jobs atomically so scheduled queues survive restarts."""
    try:
        jfile = get_jobs_file()
        ordered = sorted(
            (j for j in jobs.values() if not j.get("dry_run")),
            key=lambda j: j.get("created_at", ""),
            reverse=True,
        )[:MAX_PERSISTED_JOBS]
        serializable = []
        for j in ordered:
            item = dict(j)
            item["logs"] = (item.get("logs") or [])[-100:]
            serializable.append(item)
        jfile.parent.mkdir(parents=True, exist_ok=True)
        tmp = jfile.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(serializable, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(jfile)
    except Exception as e:
        print(f"[WARN] Failed to persist scheduled jobs: {e}", flush=True)


def append_job_log(job: Dict[str, Any], msg: str, level: str = "INFO") -> None:
    line = {
        "ts": datetime.now(TZ_THAI).strftime("%H:%M:%S"),
        "level": level,
        "msg": msg,
    }
    job.setdefault("logs", []).append(line)
    if len(job["logs"]) > 250:
        job["logs"] = job["logs"][-250:]
    broadcast("job_log", {"job_id": job["id"], "line": line})


def read_history() -> List[Dict[str, Any]]:
    hfile = get_history_file()
    if not hfile.exists():
        return []
    try:
        items = json.loads(hfile.read_text(encoding="utf-8"))
        if not isinstance(items, list):
            return []
        out = []
        for idx, it in enumerate(items):
            row = dict(it)
            row["index"] = idx
            out.append(row)
        out.reverse()
        return out
    except Exception:
        return []
