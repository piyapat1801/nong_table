"""Telegram Bot notification helper (one-way alerts + payment link button).

Reads configuration from .env / environment variables:
  - TELEGRAM_BOT_TOKEN  (required)
  - TELEGRAM_CHAT_ID    (auto-detected via getUpdates if blank & user pressed /start)
  - TELEGRAM_ENABLED    ("true"/"false", default "true")

Set TABLEDECK_DISABLE_TELEGRAM=1 (e.g., during automated tests) to suppress all sends.
"""
import asyncio
import html
import json
import os
import re
import urllib.error
import urllib.request
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from .profile import TZ_THAI
from .storage import path_lock, write_text_atomic

_VALID_TOKEN_RE = re.compile(r"^[0-9]{5,15}:[A-Za-z0-9_-]{20,}$")
_VALID_CHAT_ID_RE = re.compile(r"^-?[0-9]{1,20}$")

ROOT_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT_DIR / ".env"

DAYS_TH = ["จันทร์", "อังคาร", "พุธ", "พฤหัส", "ศุกร์", "เสาร์", "อาทิตย์"]
MONTHS_TH = [
    "", "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
    "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.",
]

_BOT_INFO_CACHE: Dict[str, Dict[str, Any]] = {}


def _parse_env_file(path: Path = ENV_FILE) -> Dict[str, str]:
    values: Dict[str, str] = {}
    if not path.exists():
        return values
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip()
            if len(v) >= 2 and ((v[0] == v[-1] == '"') or (v[0] == v[-1] == "'")):
                v = v[1:-1]
            values[k] = v
    except Exception:
        pass
    return values


def _sanitize_env_value(val: str) -> str:
    if "\r" in val or "\n" in val:
        raise ValueError("ค่าตั้งค่าต้องไม่มีการขึ้นบรรทัดใหม่")
    return val


def _redact_token(text: str, token: str) -> str:
    if not text or not token:
        return text
    return text.replace(token, _mask_token(token))


def _write_env_updates(updates: Dict[str, str], path: Path = ENV_FILE) -> None:
    clean_updates = {k: _sanitize_env_value(str(v)) for k, v in updates.items()}
    with path_lock(path):
        lines: List[str] = []
        if path.exists():
            lines = path.read_text(encoding="utf-8").splitlines()

        seen = set()
        new_lines: List[str] = []
        for raw in lines:
            stripped = raw.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                k = stripped.split("=", 1)[0].strip()
                if k in clean_updates:
                    new_lines.append(f"{k}={clean_updates[k]}")
                    seen.add(k)
                    continue
            new_lines.append(raw)

        for k, v in clean_updates.items():
            if k not in seen:
                new_lines.append(f"{k}={v}")

        text = "\n".join(new_lines) + "\n"
        write_text_atomic(path, text)

    for k, v in clean_updates.items():
        os.environ[k] = v


def _get_config() -> Dict[str, Any]:
    file_vals = _parse_env_file()
    token = (file_vals.get("TELEGRAM_BOT_TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (file_vals.get("TELEGRAM_CHAT_ID") or os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    enabled_raw = file_vals.get("TELEGRAM_ENABLED")
    if enabled_raw is None:
        enabled_raw = os.environ.get("TELEGRAM_ENABLED", "true")
    enabled = str(enabled_raw).strip().lower() not in ("0", "false", "no", "off")
    disabled_override = os.environ.get("TABLEDECK_DISABLE_TELEGRAM", "").strip().lower() in ("1", "true", "yes")
    return {
        "token": token,
        "chat_id": chat_id,
        "enabled": enabled and not disabled_override,
        "disabled_override": disabled_override,
    }


def _mask_token(token: str) -> str:
    if not token:
        return ""
    if len(token) <= 14:
        return "*" * len(token)
    return f"{token[:10]}...{token[-4:]}"


def _api_call(token: str, method: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 8.0) -> Dict[str, Any]:
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return json.loads(body)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace") if e.fp else ""
        try:
            err_json = json.loads(raw)
            desc = err_json.get("description") or raw or str(e)
        except Exception:
            desc = raw or str(e)
        return {"ok": False, "error_code": e.code, "description": _redact_token(str(desc), token)}
    except Exception as e:
        return {"ok": False, "description": _redact_token(str(e), token)}


def get_bot_info(token: Optional[str] = None, *, refresh: bool = False) -> Optional[Dict[str, Any]]:
    tok = (token or _get_config()["token"]).strip()
    if not tok:
        return None
    if not refresh and tok in _BOT_INFO_CACHE:
        return _BOT_INFO_CACHE[tok]
    res = _api_call(tok, "getMe", timeout=5.0)
    if res.get("ok") and isinstance(res.get("result"), dict):
        _BOT_INFO_CACHE[tok] = res["result"]
        return res["result"]
    return None


def get_status(*, fetch_bot: bool = False) -> Dict[str, Any]:
    cfg = _get_config()
    tok = cfg["token"]
    bot_info = get_bot_info(tok) if (fetch_bot and tok) else (_BOT_INFO_CACHE.get(tok) if tok else None)
    return {
        "has_token": bool(tok),
        "token_masked": _mask_token(tok),
        "chat_id": cfg["chat_id"],
        "enabled": cfg["enabled"],
        "configured": bool(tok and cfg["chat_id"] and cfg["enabled"]),
        "bot_name": (bot_info or {}).get("first_name"),
        "bot_username": (bot_info or {}).get("username"),
    }


def save_config(*, bot_token: Optional[str] = None, chat_id: Optional[str] = None, enabled: Optional[bool] = None) -> Dict[str, Any]:
    updates: Dict[str, str] = {}
    if bot_token is not None:
        cleaned = _sanitize_env_value(bot_token).strip()
        if cleaned:
            if not _VALID_TOKEN_RE.match(cleaned):
                raise ValueError("รูปแบบ TELEGRAM_BOT_TOKEN ไม่ถูกต้อง")
            updates["TELEGRAM_BOT_TOKEN"] = cleaned
    if chat_id is not None:
        cleaned_chat = _sanitize_env_value(chat_id).strip()
        if cleaned_chat and not _VALID_CHAT_ID_RE.match(cleaned_chat):
            raise ValueError("รูปแบบ TELEGRAM_CHAT_ID ไม่ถูกต้อง (ต้องเป็นตัวเลข)")
        updates["TELEGRAM_CHAT_ID"] = cleaned_chat
    if enabled is not None:
        updates["TELEGRAM_ENABLED"] = "true" if enabled else "false"
    if updates:
        _write_env_updates(updates)
    return get_status(fetch_bot=True)


def detect_chat_id(*, token: Optional[str] = None, save: bool = True) -> Dict[str, Any]:
    cfg = _get_config()
    tok = (token or cfg["token"]).strip()
    if not tok:
        return {"ok": False, "found": False, "message": "ยังไม่ได้ตั้งค่า TELEGRAM_BOT_TOKEN"}

    bot_info = get_bot_info(tok, refresh=True)
    if not bot_info:
        return {"ok": False, "found": False, "message": "Token ไม่ถูกต้อง หรือเชื่อมต่อ Telegram ไม่ได้"}

    bot_username = bot_info.get("username") or ""
    res = _api_call(tok, "getUpdates", {"limit": 50}, timeout=8.0)
    if not res.get("ok"):
        return {
            "ok": False,
            "found": False,
            "message": f"ดึงข้อมูลจาก Telegram ไม่สำเร็จ: {res.get('description') or 'unknown error'}",
        }

    results = res.get("result") or []
    found_chat = None
    for upd in reversed(results):
        for key in ("message", "edited_message", "channel_post", "my_chat_member"):
            obj = upd.get(key)
            if isinstance(obj, dict) and isinstance(obj.get("chat"), dict):
                found_chat = obj["chat"]
                break
        if found_chat:
            break
        cb = upd.get("callback_query")
        if isinstance(cb, dict) and isinstance((cb.get("message") or {}).get("chat"), dict):
            found_chat = cb["message"]["chat"]
            break

    if not found_chat:
        handle = f"@{bot_username}" if bot_username else "บอทของคุณ"
        return {
            "ok": True,
            "found": False,
            "bot_username": bot_username,
            "message": f"ยังไม่พบข้อความแชท — กรุณาเปิด {handle} ใน Telegram แล้วกด Start หรือพิมพ์ทัก 1 ข้อความ จากนั้นลองกดดึงอีกครั้ง",
            "status": get_status(fetch_bot=False),
        }

    chat_id_str = str(found_chat["id"])
    chat_label = (
        found_chat.get("title")
        or " ".join(x for x in [found_chat.get("first_name"), found_chat.get("last_name")] if x)
        or found_chat.get("username")
        or chat_id_str
    )
    if save:
        _write_env_updates({"TELEGRAM_BOT_TOKEN": tok, "TELEGRAM_CHAT_ID": chat_id_str})

    return {
        "ok": True,
        "found": True,
        "chat_id": chat_id_str,
        "chat_label": chat_label,
        "bot_username": bot_username,
        "message": f"พบ Chat ID แล้ว: {chat_id_str} ({chat_label})",
        "status": get_status(fetch_bot=False),
    }


def send_message(
    text: str,
    *,
    reply_markup: Optional[Dict[str, Any]] = None,
    parse_mode: str = "HTML",
    disable_web_page_preview: bool = True,
    auto_detect_chat: bool = True,
    timeout: float = 8.0,
) -> Dict[str, Any]:
    cfg = _get_config()
    if cfg["disabled_override"]:
        return {"ok": False, "skipped": True, "description": "disabled by env"}
    if not cfg["enabled"]:
        return {"ok": False, "skipped": True, "description": "Telegram notifications disabled"}
    tok = cfg["token"]
    if not tok:
        return {"ok": False, "skipped": True, "description": "TELEGRAM_BOT_TOKEN not set"}

    chat_id = cfg["chat_id"]
    if not chat_id and auto_detect_chat:
        det = detect_chat_id(token=tok, save=True)
        if det.get("found"):
            chat_id = det["chat_id"]
    if not chat_id:
        return {
            "ok": False,
            "skipped": True,
            "description": "ยังไม่มี TELEGRAM_CHAT_ID (กรุณากด Start ที่บอทใน Telegram ก่อน)",
        }

    payload: Dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": parse_mode,
        "disable_web_page_preview": disable_web_page_preview,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    res = _api_call(tok, "sendMessage", payload, timeout=timeout)
    # Fallback without inline button if Telegram rejects reply_markup URL (HTTP 400)
    if not res.get("ok") and reply_markup and res.get("error_code") == 400:
        payload_plain = {k: v for k, v in payload.items() if k != "reply_markup"}
        return _api_call(tok, "sendMessage", payload_plain, timeout=timeout)
    return res


def _format_thai_date(d: Any) -> str:
    if isinstance(d, str):
        try:
            d = datetime.strptime(d, "%Y-%m-%d").date()
        except Exception:
            return d
    if isinstance(d, date):
        return f"{DAYS_TH[d.weekday()]}ที่ {d.day} {MONTHS_TH[d.month]} {d.year + 543}"
    return str(d)


def _esc(val: Any) -> str:
    return html.escape(str(val), quote=False)


def build_success_message(
    *,
    shop_name: str,
    guest_name: str,
    person: int,
    target_date: Any,
    order_id: Any = None,
    payment_url: Optional[str] = None,
    price: Any = None,
    seats: Optional[List[str]] = None,
    arrival_time: Optional[str] = None,
    ms: Optional[float] = None,
    account_label: Optional[str] = None,
    sibling_note: Optional[str] = None,
) -> tuple:
    lines = [
        "✅ <b>จองโต๊ะสำเร็จ!</b>",
        "",
        f"🏪 <b>ร้าน:</b> {_esc(shop_name)}",
    ]
    if account_label:
        lines.append(f"🔑 <b>บัญชี:</b> {_esc(account_label)}")
    lines.extend([
        f"📅 <b>วันที่:</b> {_esc(_format_thai_date(target_date))}",
        f"👤 <b>ชื่อผู้จอง:</b> {_esc(guest_name)} ({int(person)} คน)",
    ])
    if seats:
        lines.append(f"🪑 <b>โต๊ะ:</b> {_esc(', '.join(seats))}")
    if arrival_time:
        lines.append(f"⏰ <b>รับโต๊ะ:</b> ไม่เกิน {_esc(arrival_time)} น.")
    if order_id is not None and str(order_id) not in ("", "?"):
        lines.append(f"🔖 <b>Order ID:</b> <code>{_esc(order_id)}</code>")
    if ms is not None:
        lines.append(f"⚡ <b>ความเร็ว:</b> {round(ms)} ms")
    if sibling_note:
        lines.append(f"🛡️ {_esc(sibling_note)}")

    lines.append("")
    reply_markup = None
    if payment_url and str(payment_url).startswith(("http://", "https://")):
        lines.append("💳 <b>ลิงก์ชำระเงิน:</b>")
        lines.append(_esc(payment_url))
        lines.append("⚠️ รีบโอนมัดจำภายในเวลาที่ร้านกำหนดนะครับ")
        reply_markup = {
            "inline_keyboard": [
                [{"text": "💳 เปิดหน้าชำระเงิน", "url": str(payment_url)}]
            ]
        }
    elif price == 0:
        lines.append("🎟️ <b>ค่ามัดจำ:</b> ฟรี (ไม่ต้องชำระเงิน)")
    else:
        lines.append("ℹ️ ไม่มีลิงก์ชำระเงินแนบมา")

    return "\n".join(lines), reply_markup


def build_failure_message(
    *,
    shop_name: str,
    guest_name: str,
    person: int,
    target_date: Any,
    error: str,
    seats: Optional[List[str]] = None,
    arrival_time: Optional[str] = None,
    account_label: Optional[str] = None,
) -> str:
    err_text = str(error or "ไม่ทราบสาเหตุ")
    if len(err_text) > 500:
        err_text = err_text[:497] + "..."
    lines = [
        "❌ <b>จองโต๊ะไม่สำเร็จ</b>",
        "",
        f"🏪 <b>ร้าน:</b> {_esc(shop_name)}",
    ]
    if account_label:
        lines.append(f"🔑 <b>บัญชี:</b> {_esc(account_label)}")
    lines.extend([
        f"📅 <b>วันที่:</b> {_esc(_format_thai_date(target_date))}",
        f"👤 <b>ชื่อผู้จอง:</b> {_esc(guest_name)} ({int(person)} คน)",
    ])
    if seats:
        lines.append(f"🪑 <b>โต๊ะที่เลือก:</b> {_esc(', '.join(seats))}")
    if arrival_time:
        lines.append(f"⏰ <b>รับโต๊ะ:</b> ไม่เกิน {_esc(arrival_time)} น.")
    lines.append(f"⚠️ <b>สาเหตุ:</b> {_esc(err_text)}")
    return "\n".join(lines)


async def notify_booking_success(
    *,
    shop_name: str,
    guest_name: str,
    person: int,
    target_date: Any,
    order_id: Any = None,
    payment_url: Optional[str] = None,
    price: Any = None,
    seats: Optional[List[str]] = None,
    arrival_time: Optional[str] = None,
    ms: Optional[float] = None,
    account_label: Optional[str] = None,
    sibling_note: Optional[str] = None,
    logger=None,
) -> Dict[str, Any]:
    text, reply_markup = build_success_message(
        shop_name=shop_name,
        guest_name=guest_name,
        person=person,
        target_date=target_date,
        order_id=order_id,
        payment_url=payment_url,
        price=price,
        seats=seats,
        arrival_time=arrival_time,
        ms=ms,
        account_label=account_label,
        sibling_note=sibling_note,
    )
    try:
        res = await asyncio.to_thread(
            send_message,
            text,
            reply_markup=reply_markup,
            disable_web_page_preview=False,
        )
        if res.get("ok"):
            if logger:
                logger.info("  📨 ส่งแจ้งเตือน Telegram พร้อมลิงก์ชำระเงินแล้ว")
        elif not res.get("skipped") and logger:
            logger.warning("  ⚠️ ส่ง Telegram ไม่สำเร็จ: %s", res.get("description"))
        return res
    except Exception as e:
        if logger:
            logger.warning("  ⚠️ ส่ง Telegram ไม่สำเร็จ: %s", e)
        return {"ok": False, "description": str(e)}


async def notify_booking_failed(
    *,
    shop_name: str,
    guest_name: str,
    person: int,
    target_date: Any,
    error: str,
    seats: Optional[List[str]] = None,
    arrival_time: Optional[str] = None,
    account_label: Optional[str] = None,
    logger=None,
) -> Dict[str, Any]:
    text = build_failure_message(
        shop_name=shop_name,
        guest_name=guest_name,
        person=person,
        target_date=target_date,
        error=error,
        seats=seats,
        arrival_time=arrival_time,
        account_label=account_label,
    )
    try:
        res = await asyncio.to_thread(send_message, text)
        if res.get("ok"):
            if logger:
                logger.info("  📨 ส่งแจ้งเตือนผลล้มเหลวเข้า Telegram แล้ว")
        elif not res.get("skipped") and logger:
            logger.warning("  ⚠️ ส่ง Telegram ไม่สำเร็จ: %s", res.get("description"))
        return res
    except Exception as e:
        if logger:
            logger.warning("  ⚠️ ส่ง Telegram ไม่สำเร็จ: %s", e)
        return {"ok": False, "description": str(e)}


async def notify_test() -> Dict[str, Any]:
    now_str = datetime.now(TZ_THAI).strftime("%d/%m/%Y %H:%M:%S")
    text = (
        "🔔 <b>ทดสอบแจ้งเตือน TableDeck สำเร็จ!</b>\n\n"
        "น้องจองโต๊ะเชื่อมต่อเรียบร้อยแล้ว\n"
        "เมื่อจองโต๊ะสำเร็จหรือพลาด ระบบจะส่งผลพร้อมลิงก์ชำระเงินมาที่นี่ทันที\n\n"
        f"🕒 <code>{now_str} (ICT)</code>"
    )
    return await asyncio.to_thread(send_message, text)


def build_session_expired_message(
    *,
    shop_name: str,
    account_label: str,
    target_date: Any,
    fire_at_str: str,
    minutes_left: int,
    checkpoint: str = "",
) -> str:
    cp_tag = f" ({_esc(checkpoint)})" if checkpoint else ""
    lines = [
        f"⚠️ <b>เตือนด่วน: Session หมดอายุก่อนเปิดจอง!</b>{cp_tag}",
        "",
        f"🏪 <b>ร้าน:</b> {_esc(shop_name)}",
        f"🔑 <b>บัญชี:</b> {_esc(account_label)}",
        f"📅 <b>วันที่จะจอง:</b> {_esc(_format_thai_date(target_date))}",
        f"⏰ <b>เปิดจอง:</b> {_esc(fire_at_str)} น. (เหลืออีก ~{int(minutes_left)} นาที)",
        "",
        "👉 เปิด TableDeck แล้วกด <b>Login LINE</b> ให้บัญชีนี้ใหม่ได้เลยครับ",
        "ℹ️ คิวจองยังอยู่ครบ ไม่ถูกยกเลิก เมื่อ Login ใหม่เสร็จบอทจะใช้ Session ใหม่ยิงต่อให้อัตโนมัติ",
    ]
    return "\n".join(lines)


async def notify_session_expired(
    *,
    shop_name: str,
    account_label: str,
    target_date: Any,
    fire_at_str: str,
    minutes_left: int,
    checkpoint: str = "",
    logger=None,
) -> Dict[str, Any]:
    text = build_session_expired_message(
        shop_name=shop_name,
        account_label=account_label,
        target_date=target_date,
        fire_at_str=fire_at_str,
        minutes_left=minutes_left,
        checkpoint=checkpoint,
    )
    try:
        res = await asyncio.to_thread(send_message, text)
        if res.get("ok") and logger:
            logger.info("  📨 ส่งแจ้งเตือน Session หมดอายุเข้า Telegram แล้ว")
        elif not res.get("skipped") and logger:
            logger.warning("  ⚠️ ส่ง Telegram เตือน Session ไม่สำเร็จ: %s", res.get("description"))
        return res
    except Exception as e:
        if logger:
            logger.warning("  ⚠️ ส่ง Telegram เตือน Session ไม่สำเร็จ: %s", e)
        return {"ok": False, "description": str(e)}
