"""Interactive Playwright LINE login & session verification per (shop, account)."""
import asyncio
import json
from datetime import datetime
from typing import Any, Dict, Optional

from fastapi import HTTPException
from playwright.async_api import async_playwright

from app import state
from engine import accounts as account_store
from engine.profile import TZ_THAI, load_profile
from engine.session import check_session, get_session_file


async def cleanup_login_unlocked(key: str) -> None:
    entry = state.active_logins.pop(key, None)
    if not entry:
        return
    t = entry.get("task")
    if t and not t.done() and t is not asyncio.current_task():
        t.cancel()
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


async def cleanup_login(key: str) -> None:
    async with state.get_lock(state.login_locks, key):
        await cleanup_login_unlocked(key)


async def check_account_session(slug: str, account_id: str) -> Dict[str, Any]:
    state.require_shop_exists(slug)
    try:
        acc_id = account_store.normalize_account_id(account_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not account_store.get_account(slug, acc_id):
        raise HTTPException(404, f"ไม่พบบัญชี '{acc_id}' ในร้าน '{slug}'")
    profile = load_profile(slug)
    ok = await check_session(profile, account_id=acc_id)
    state.session_cache[state.acct_key(slug, acc_id)] = {
        "valid": ok,
        "checked_at": datetime.now(TZ_THAI).isoformat(),
    }
    if ok:
        for j in state.jobs.values():
            if (
                j.get("shop") == slug
                and (j.get("account_id") or account_store.DEFAULT_ACCOUNT_ID) == acc_id
                and j.get("session_warning")
            ):
                j["session_warning"] = None
                state.broadcast("job_update", state.job_sse_payload(j))
    return state.broadcast_shop_session(slug, acc_id)


async def save_active_login(
    slug: str,
    account_id: str = account_store.DEFAULT_ACCOUNT_ID,
    *,
    from_watcher: bool = False,
) -> Optional[Dict[str, Any]]:
    acc_id = account_store.normalize_account_id(account_id)
    key = state.acct_key(slug, acc_id)
    async with state.get_lock(state.login_locks, key):
        entry = state.active_logins.get(key)
        if not entry:
            if from_watcher:
                return None
            raise HTTPException(400, "ไม่ได้เปิดหน้าต่าง Login สำหรับบัญชีนี้อยู่")
        ctx = entry["ctx"]
        profile = load_profile(slug)
        storage = await ctx.storage_state()
        sess = get_session_file(profile, acc_id, for_write=True)
        tmp = sess.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(storage, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(sess)
        await cleanup_login_unlocked(key)

    ok = await check_session(profile, account_id=acc_id)
    state.session_cache[key] = {"valid": ok, "checked_at": datetime.now(TZ_THAI).isoformat()}
    if ok:
        for j in state.jobs.values():
            if (
                j.get("shop") == slug
                and (j.get("account_id") or account_store.DEFAULT_ACCOUNT_ID) == acc_id
                and j.get("session_warning")
            ):
                j["session_warning"] = None
                state.broadcast("job_update", state.job_sse_payload(j))
    return state.broadcast_shop_session(slug, acc_id)


async def start_account_login(slug: str, account_id: str) -> Dict[str, Any]:
    state.require_shop_exists(slug)
    try:
        acc_id = account_store.normalize_account_id(account_id)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not account_store.get_account(slug, acc_id):
        raise HTTPException(404, f"ไม่พบบัญชี '{acc_id}' ในร้าน '{slug}'")

    key = state.acct_key(slug, acc_id)
    if key in state.active_logins:
        return {"started": True, "already_open": True}

    profile = load_profile(slug)
    ready_sel = profile.selectors.get("session_ready") or profile.sel("name")

    pw = await async_playwright().start()
    try:
        browser = await pw.chromium.launch(headless=False)
        ctx = await browser.new_context(
            viewport={"width": 430, "height": 860},
            user_agent=profile.user_agent,
        )
        page = await ctx.new_page()
        await page.goto(profile.booking_url, wait_until="domcontentloaded", timeout=30000)
    except Exception as e:
        try:
            await pw.stop()
        except Exception:
            pass
        raise HTTPException(500, f"เปิดเบราว์เซอร์ไม่สำเร็จ: {e}")

    async def watcher():
        try:
            await asyncio.sleep(3.0)
            for _ in range(300):
                if key not in state.active_logins:
                    return
                if page.is_closed():
                    break
                cur_url = page.url.lower()
                is_auth = any(k in cur_url for k in ("/auth", "login", "signin", "sign-in", "line.me"))
                if not is_auth and profile.booking_url.split("://")[1].split("/")[0] in cur_url:
                    try:
                        has_user = await page.evaluate("""async () => {
                            try {
                                const r = await fetch('/api/auth/session');
                                if (!r.ok) return false;
                                const d = await r.json();
                                return !!(d && d.user);
                            } catch { return false; }
                        }""")
                        if has_user:
                            await asyncio.sleep(0.8)
                            await save_active_login(slug, acc_id, from_watcher=True)
                            return
                        loc = page.locator(ready_sel).first
                        if await loc.count() > 0 and await loc.is_visible():
                            await asyncio.sleep(0.8)
                            await save_active_login(slug, acc_id, from_watcher=True)
                            return
                    except Exception:
                        pass
                await asyncio.sleep(1.0)
        except asyncio.CancelledError:
            return
        finally:
            if key in state.active_logins:
                await cleanup_login(key)
                state.broadcast_shop_session(slug, acc_id)

    entry = {"pw": pw, "browser": browser, "ctx": ctx, "page": page, "task": None}
    state.active_logins[key] = entry
    entry["task"] = asyncio.create_task(watcher())
    state.broadcast_shop_session(slug, acc_id)
    return {"started": True, "url": profile.booking_url, "account_id": acc_id}
