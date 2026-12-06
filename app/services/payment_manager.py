"""Session-backed payment browser window launcher."""
import asyncio
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from fastapi import HTTPException
from playwright.async_api import async_playwright

from app import state
from engine import accounts as account_store
from engine.profile import SHOPS_DIR, load_profile
from engine.session import get_session_file


def validate_payment_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not host:
        raise HTTPException(400, "ลิงก์ชำระเงินไม่ถูกต้อง (ต้องเป็น http/https)")
    if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
        raise HTTPException(400, "ไม่อนุญาตให้เปิดลิงก์ภายในเครื่อง")
    return url


async def cleanup_payment_window(pkey: str) -> None:
    async with state.get_lock(state.payment_locks, pkey):
        entry = state.active_payments.pop(pkey, None)
        if not entry:
            return
        browser = entry.get("browser")
        if browser:
            try:
                await browser.close()
            except Exception:
                pass
        pw = entry.get("pw")
        if pw:
            try:
                await pw.stop()
            except Exception:
                pass


async def open_payment_window(
    slug: str,
    raw_url: str,
    order_id: Optional[str] = None,
    account_id: Optional[str] = None,
) -> Dict[str, Any]:
    if not (SHOPS_DIR / f"{slug}.json").exists():
        raise HTTPException(404, f"ไม่พบร้าน '{slug}'")
    acc_id = account_store.normalize_account_id(account_id)
    url = validate_payment_url(raw_url)
    pkey = f"{slug}:{acc_id}:{url}"

    async with state.get_lock(state.payment_locks, pkey):
        existing = state.active_payments.get(pkey)
        if existing:
            page = existing.get("page")
            if page and not page.is_closed():
                try:
                    await page.bring_to_front()
                    return {
                        "opened": True,
                        "already_open": True,
                        "used_session": bool(existing.get("used_session")),
                        "account_id": acc_id,
                        "url": url,
                    }
                except Exception:
                    pass
            state.active_payments.pop(pkey, None)
            try:
                if existing.get("browser"):
                    await existing["browser"].close()
            except Exception:
                pass
            try:
                if existing.get("pw"):
                    await existing["pw"].stop()
            except Exception:
                pass

        profile = load_profile(slug)
        sess = get_session_file(profile, acc_id)
        used_session = sess.exists()

        pw = await async_playwright().start()
        browser = None
        try:
            browser = await pw.chromium.launch(
                headless=False,
                args=["--disable-blink-features=AutomationControlled"],
            )
            ctx_kwargs: Dict[str, Any] = {
                "viewport": {"width": 520, "height": 880},
                "user_agent": profile.user_agent,
            }
            if used_session:
                ctx_kwargs["storage_state"] = str(sess)
            ctx = await browser.new_context(**ctx_kwargs)
            page = await ctx.new_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            try:
                await page.bring_to_front()
            except Exception:
                pass
        except Exception as e:
            if browser:
                try:
                    await browser.close()
                except Exception:
                    pass
            try:
                await pw.stop()
            except Exception:
                pass
            raise HTTPException(500, f"เปิดหน้าต่างชำระเงินไม่สำเร็จ: {e}")

        state.active_payments[pkey] = {
            "pw": pw,
            "browser": browser,
            "ctx": ctx,
            "page": page,
            "shop": slug,
            "url": url,
            "order_id": order_id,
            "used_session": used_session,
        }

        def _schedule_cleanup():
            if pkey in state.active_payments:
                asyncio.create_task(cleanup_payment_window(pkey))

        browser.on("disconnected", lambda: _schedule_cleanup())
        page.on("close", lambda: _schedule_cleanup())

        return {
            "opened": True,
            "already_open": False,
            "used_session": used_session,
            "account_id": acc_id,
            "url": url,
        }
