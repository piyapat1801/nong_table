"""Session — ตรวจว่า session ยังใช้ได้ + renew ด้วย LINE login (รองรับ Multi-account)"""
import asyncio
import json
from pathlib import Path
from typing import Optional

from playwright.async_api import async_playwright

from .accounts import (
    DEFAULT_ACCOUNT_ID,
    LEGACY_ROOT_SESSION,
    ROOT_DIR,
    get_account_session_file,
    get_sessions_dir,
)
from .storage import write_json_atomic

SESSIONS_DIR = get_sessions_dir()
SESSION_FILE = LEGACY_ROOT_SESSION  # legacy default (ratchhour)


def get_session_file(
    profile_or_slug=None,
    account_id: Optional[str] = None,
    *,
    for_write: bool = False,
) -> Path:
    """คืน path ของ session แยกต่อร้านและบัญชี (sessions/<slug>/<account_id>.json)
    auto-migrate จาก sessions/<slug>.json เดิมเป็น default อัตโนมัติ (แบบไม่ลบไฟล์เก่า)
    """
    return get_account_session_file(profile_or_slug, account_id, for_write=for_write)


async def check_session_detailed(profile, logger=None, *, account_id: Optional[str] = None) -> Optional[bool]:
    """ตรวจ session แบบแยกกรณี:
    - True  : session ใช้งานได้จริง
    - False : session ไม่มีไฟล์หรือหมดอายุแน่นอน (redirect login / auth=false)
    - None  : error ชั่วคราวจากเครือข่าย/timeout (ไม่ควรตีความว่า session หมดอายุ)
    """
    sess = get_session_file(profile, account_id)
    if not sess.exists():
        return False
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            ctx  = await browser.new_context(
                storage_state=str(sess), **profile.ctx_opts()
            )
            page = await ctx.new_page()
            await page.goto(profile.booking_url,
                            wait_until="domcontentloaded", timeout=15000)
            url_l = page.url.lower()
            if any(k in url_l for k in ("/auth", "login", "signin", "sign-in", "line.me")):
                return False

            # 1) เช็ค NextAuth /api/auth/session ก่อน (ทำงานได้ 24 ชม. แม้นอกเวลาเปิดจองที่เว็บซ่อนฟอร์ม)
            try:
                auth_state = await page.evaluate("""async () => {
                    try {
                        const r = await fetch('/api/auth/session', { cache: 'no-store' });
                        if (!r.ok) return null;
                        const d = await r.json();
                        return !!(d && d.user);
                    } catch { return null; }
                }""")
                if auth_state is not None:
                    if logger:
                        logger.debug("check_session (/api/auth/session): ok=%s url=%s", auth_state, page.url)
                    return bool(auth_state)
            except Exception:
                pass

            # 2) Fallback สำหรับร้านที่ไม่ใช่ NextAuth: เช็ค selector + URL
            ready_sel = profile.selectors.get("session_ready") or profile.sel("name")
            try:
                await page.wait_for_selector(ready_sel, timeout=8000)
            except Exception:
                if logger:
                    logger.debug("check_session: ready selector not found (url=%s)", page.url)
                return False
            url = page.url.lower()
            ok = not any(k in url for k in ("/auth", "login", "signin", "sign-in", "line.me"))
            if logger:
                logger.debug("check_session: url=%s ok=%s", page.url, ok)
            return ok
        except Exception as e:
            if logger:
                logger.debug("check_session transient error: %s", e)
            return None
        finally:
            await browser.close()


async def check_session(profile, logger=None, *, account_id: Optional[str] = None) -> bool:
    """โหลดหน้าจองทดสอบ — ตรวจว่าฟอร์มโหลดขึ้นจริงและไม่ redirect ไป login"""
    res = await check_session_detailed(profile, logger=logger, account_id=account_id)
    return bool(res)


async def renew_session(profile, logger=None, *, account_id: Optional[str] = None):
    """เปิด browser แบบ visible ให้ login ด้วย LINE แล้วบันทึก session ใหม่"""
    msg = [
        "\n  🌐 เปิด browser สำหรับ login...",
        "  ─────────────────────────────────────────────",
        "  1. Login ด้วย LINE ในหน้าต่างที่เปิดขึ้น",
        "  2. เมื่อเห็นหน้าจองโต๊ะแล้ว กลับมากด Enter ที่นี่",
        "  ─────────────────────────────────────────────",
    ]
    for m in msg:
        (logger.info if logger else print)(m)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, args=["--start-maximized"])
        try:
            ctx  = await browser.new_context(
                viewport={"width": 430, "height": 932},
                user_agent=profile.user_agent,
            )
            page = await ctx.new_page()
            await page.goto(profile.booking_url)
            await asyncio.to_thread(input, "\n  กด Enter เมื่อ login สำเร็จแล้ว...")
            storage = await ctx.storage_state()
            sess = get_session_file(profile, account_id, for_write=True)
            write_json_atomic(sess, storage, trailing_newline=False)
            if logger:
                try:
                    rel = sess.relative_to(ROOT_DIR)
                except Exception:
                    rel = sess
                logger.info("  ✅ บันทึก session แล้ว → %s", rel)
        finally:
            await browser.close()
