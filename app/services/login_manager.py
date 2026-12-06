"""Interactive Playwright LINE login & session verification per (shop, account)."""
import asyncio
from datetime import datetime
from typing import Any, Dict, Optional

from fastapi import HTTPException
from playwright.async_api import async_playwright

from app import state
from engine import accounts as account_store
from engine.profile import TZ_THAI
from engine.session import check_session, get_session_file
from engine.storage import write_json_atomic


def _invalidate_watchdog_cache(slug: str, account_id: str) -> None:
    try:
        from app.services.job_runner import session_watchdog
        session_watchdog.invalidate_cache(slug, account_id)
    except Exception:
        pass


def clear_job_session_warnings(slug: str, account_id: str) -> None:
    """Clear session_warning on matching jobs, persist to disk, and invalidate watchdog cache."""
    _invalidate_watchdog_cache(slug, account_id)
    changed_real = False
    for j in list(state.jobs.values()):
        if (
            j.get("shop") == slug
            and (j.get("account_id") or account_store.DEFAULT_ACCOUNT_ID) == account_id
            and j.get("session_warning")
        ):
            j["session_warning"] = None
            if not j.get("dry_run"):
                changed_real = True
            state.broadcast("job_update", state.job_sse_payload(j))
    if changed_real:
        state.save_jobs_to_disk()


async def cleanup_login_unlocked(
    key: str,
    expected_entry: Optional[Dict[str, Any]] = None,
) -> bool:
    current = state.active_logins.get(key)
    if not current:
        return False
    if expected_entry is not None and current is not expected_entry:
        return False
    entry = state.active_logins.pop(key, None)
    if not entry:
        return False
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
    return True


async def cleanup_login(
    key: str,
    expected_entry: Optional[Dict[str, Any]] = None,
) -> bool:
    async with state.get_lock(state.login_locks, key):
        return await cleanup_login_unlocked(key, expected_entry=expected_entry)


async def check_account_session(slug: str, account_id: str) -> Dict[str, Any]:
    safe_slug = state.require_shop_exists(slug)
    acc_id = state.parse_account_id(account_id)
    if not account_store.get_account(safe_slug, acc_id):
        raise HTTPException(404, f"ไม่พบบัญชี '{acc_id}' ในร้าน '{safe_slug}'")
    profile = state.load_shop_profile(safe_slug)
    ok = await check_session(profile, account_id=acc_id)
    state.session_cache[state.acct_key(safe_slug, acc_id)] = {
        "valid": ok,
        "checked_at": datetime.now(TZ_THAI).isoformat(),
    }
    _invalidate_watchdog_cache(safe_slug, acc_id)
    if ok:
        clear_job_session_warnings(safe_slug, acc_id)
    return state.broadcast_shop_session(safe_slug, acc_id, reason="check")


async def save_active_login(
    slug: str,
    account_id: str = account_store.DEFAULT_ACCOUNT_ID,
    *,
    from_watcher: bool = False,
) -> Optional[Dict[str, Any]]:
    safe_slug = state.require_shop_exists(slug)
    acc_id = state.parse_account_id(account_id)
    key = state.acct_key(safe_slug, acc_id)
    profile = state.load_shop_profile(safe_slug)

    async with state.get_lock(state.login_locks, key):
        entry = state.active_logins.get(key)
        if not entry:
            if from_watcher:
                return None
            raise HTTPException(400, "ไม่ได้เปิดหน้าต่าง Login สำหรับบัญชีนี้อยู่")
        ctx = entry["ctx"]
        try:
            storage = await ctx.storage_state()
        except Exception as err:
            await cleanup_login_unlocked(key, expected_entry=entry)
            if from_watcher:
                return None
            raise HTTPException(400, f"หน้าต่าง Login ถูกปิดไปแล้ว ({err})")
        sess = get_session_file(profile, acc_id, for_write=True)
        write_json_atomic(sess, storage, trailing_newline=False)
        await cleanup_login_unlocked(key, expected_entry=entry)

    ok = await check_session(profile, account_id=acc_id)
    state.session_cache[key] = {"valid": ok, "checked_at": datetime.now(TZ_THAI).isoformat()}
    _invalidate_watchdog_cache(safe_slug, acc_id)
    if ok:
        clear_job_session_warnings(safe_slug, acc_id)
    return state.broadcast_shop_session(safe_slug, acc_id, reason="login_saved")


async def start_account_login(slug: str, account_id: str) -> Dict[str, Any]:
    safe_slug = state.require_shop_exists(slug)
    acc_id = state.parse_account_id(account_id)
    if not account_store.get_account(safe_slug, acc_id):
        raise HTTPException(404, f"ไม่พบบัญชี '{acc_id}' ในร้าน '{safe_slug}'")

    key = state.acct_key(safe_slug, acc_id)
    profile = state.load_shop_profile(safe_slug)
    ready_sel = profile.selectors.get("session_ready") or profile.sel("name")

    async with state.get_lock(state.login_locks, key):
        if key in state.active_logins:
            return {"started": True, "already_open": True, "account_id": acc_id}

        pw = await async_playwright().start()
        browser = None
        try:
            browser = await pw.chromium.launch(headless=False)
            ctx = await browser.new_context(
                viewport={"width": 430, "height": 860},
                user_agent=profile.user_agent,
            )
            page = await ctx.new_page()
            await page.goto(profile.booking_url, wait_until="domcontentloaded", timeout=30000)
        except Exception as e:
            if browser is not None:
                try:
                    await browser.close()
                except Exception:
                    pass
            try:
                await pw.stop()
            except Exception:
                pass
            raise HTTPException(500, f"เปิดเบราว์เซอร์ไม่สำเร็จ: {e}")

        entry: Dict[str, Any] = {"pw": pw, "browser": browser, "ctx": ctx, "page": page, "task": None}

        async def watcher(my_entry=entry):
            try:
                await asyncio.sleep(3.0)
                for _ in range(300):
                    if state.active_logins.get(key) is not my_entry:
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
                                await save_active_login(safe_slug, acc_id, from_watcher=True)
                                return
                            loc = page.locator(ready_sel).first
                            if await loc.count() > 0 and await loc.is_visible():
                                await asyncio.sleep(0.8)
                                await save_active_login(safe_slug, acc_id, from_watcher=True)
                                return
                        except Exception:
                            pass
                    await asyncio.sleep(1.0)
            except asyncio.CancelledError:
                return
            finally:
                if state.active_logins.get(key) is my_entry:
                    cleaned = await cleanup_login(key, expected_entry=my_entry)
                    if cleaned:
                        state.broadcast_shop_session(safe_slug, acc_id, reason="login_closed")

        state.active_logins[key] = entry
        entry["task"] = asyncio.create_task(watcher())

    state.broadcast_shop_session(safe_slug, acc_id, reason="login_started")
    return {"started": True, "already_open": False, "url": profile.booking_url, "account_id": acc_id}
