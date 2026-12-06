"""Session-backed payment browser window launcher."""
import asyncio
import ipaddress
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from fastapi import HTTPException
from playwright.async_api import async_playwright

from app import state
from engine.session import get_session_file


def validate_payment_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme not in ("http", "https") or not host:
        raise HTTPException(400, "ลิงก์ชำระเงินไม่ถูกต้อง (ต้องเป็น http/https)")
    if host == "localhost" or host.endswith(".localhost") or host in ("0.0.0.0", "::1"):
        raise HTTPException(400, "ไม่อนุญาตให้เปิดลิงก์ภายในเครื่อง")
    # Block all loopback, private, link-local, unspecified, multicast, or reserved IP literals
    try:
        ip = ipaddress.ip_address(host)
        if (
            ip.is_loopback
            or ip.is_private
            or ip.is_link_local
            or ip.is_unspecified
            or ip.is_reserved
            or ip.is_multicast
        ):
            raise HTTPException(400, "ไม่อนุญาตให้เปิดลิงก์ภายในเครื่องหรือเครือข่ายภายใน")
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            v4 = ip.ipv4_mapped
            if v4.is_loopback or v4.is_private or v4.is_link_local or v4.is_unspecified or v4.is_reserved:
                raise HTTPException(400, "ไม่อนุญาตให้เปิดลิงก์ภายในเครื่องหรือเครือข่ายภายใน")
    except ValueError:
        # Also block numeric/hex/octal single-integer IPv4 forms like http://2130706433 or 0x7f000001
        if host.startswith("0x") or host.isdigit():
            raise HTTPException(400, "ไม่อนุญาตให้เปิดลิงก์ภายในเครื่อง")
    return url


async def cleanup_payment_window(
    pkey: str,
    expected_entry: Optional[Dict[str, Any]] = None,
) -> None:
    async with state.get_lock(state.payment_locks, pkey):
        current = state.active_payments.get(pkey)
        if not current:
            return
        if expected_entry is not None and current is not expected_entry:
            return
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
    # Prune idle lock entry if no longer active
    if pkey not in state.active_payments:
        lock = state.payment_locks.get(pkey)
        if lock is not None and not lock.locked():
            state.payment_locks.pop(pkey, None)


async def open_payment_window(
    slug: str,
    raw_url: str,
    order_id: Optional[str] = None,
    account_id: Optional[str] = None,
) -> Dict[str, Any]:
    safe_slug = state.require_shop_exists(slug)
    acc_id = state.parse_account_id(account_id)
    url = validate_payment_url(raw_url)
    pkey = f"{safe_slug}:{acc_id}:{url}"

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

        profile = state.load_shop_profile(safe_slug)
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

        entry: Dict[str, Any] = {
            "pw": pw,
            "browser": browser,
            "ctx": ctx,
            "page": page,
            "shop": safe_slug,
            "url": url,
            "order_id": order_id,
            "used_session": used_session,
        }
        state.active_payments[pkey] = entry

        def _schedule_cleanup(check_pages: bool = False):
            if state.active_payments.get(pkey) is not entry:
                return
            if check_pages:
                try:
                    if len(ctx.pages) > 0:
                        return
                except Exception:
                    pass
            state.track_background_task(cleanup_payment_window(pkey, expected_entry=entry))

        browser.on("disconnected", lambda: _schedule_cleanup(check_pages=False))
        page.on("close", lambda: _schedule_cleanup(check_pages=True))

        return {
            "opened": True,
            "already_open": False,
            "used_session": used_session,
            "account_id": acc_id,
            "url": url,
        }
