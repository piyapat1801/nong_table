"""Multi-account CRUD, session checks, and interactive login routes."""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from app import state
from app.schemas import CreateAccountRequest, UpdateAccountRequest
from app.services.login_manager import (
    check_account_session,
    cleanup_login,
    clear_job_session_warnings,
    save_active_login,
    start_account_login,
)
from engine import accounts as account_store
from engine.profile import TZ_THAI
from engine.session import check_session

router = APIRouter()


@router.post("/api/shops/{slug}/check-session")
async def api_check_session(slug: str, account_id: Optional[str] = Query(default=None)):
    return await check_account_session(slug, account_id or account_store.DEFAULT_ACCOUNT_ID)


@router.post("/api/shops/{slug}/accounts/{account_id}/check-session")
async def api_check_account_session(slug: str, account_id: str):
    return await check_account_session(slug, account_id)


@router.post("/api/shops/{slug}/check-all-sessions")
async def api_check_all_sessions(slug: str):
    safe_slug = state.require_shop_exists(slug)
    accounts = account_store.list_accounts(safe_slug)
    profile = state.load_shop_profile(safe_slug)
    for acc in accounts:
        acc_id = acc["id"]
        ok = await check_session(profile, account_id=acc_id)
        state.session_cache[state.acct_key(safe_slug, acc_id)] = {
            "valid": ok,
            "checked_at": datetime.now(TZ_THAI).isoformat(),
        }
        if ok:
            clear_job_session_warnings(safe_slug, acc_id)
    shop_data = state.serialize_shop(safe_slug)
    state.broadcast("shop_update", shop_data)
    return shop_data


@router.post("/api/shops/{slug}/accounts")
async def api_create_account(slug: str, body: CreateAccountRequest):
    safe_slug = state.require_shop_exists(slug)
    try:
        created = account_store.create_account(safe_slug, body.label, body.default_phone)
    except ValueError as e:
        raise HTTPException(400, str(e))
    shop_data = state.serialize_shop(safe_slug)
    serialized = next((a for a in shop_data["accounts"] if a["id"] == created["id"]), created)
    state.broadcast("shop_update", shop_data)
    return {"account": serialized, "shop": shop_data}


@router.patch("/api/shops/{slug}/accounts/{account_id}")
async def api_update_account(slug: str, account_id: str, body: UpdateAccountRequest):
    safe_slug = state.require_shop_exists(slug)
    acc_id = state.parse_account_id(account_id)
    try:
        updated = account_store.update_account(
            safe_slug, acc_id, label=body.label, default_phone=body.default_phone
        )
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    shop_data = state.serialize_shop(safe_slug)
    serialized = next((a for a in shop_data["accounts"] if a["id"] == updated["id"]), updated)
    state.broadcast("shop_update", shop_data)
    return {"account": serialized, "shop": shop_data}


@router.delete("/api/shops/{slug}/accounts/{account_id}")
async def api_delete_account(slug: str, account_id: str):
    safe_slug = state.require_shop_exists(slug)
    acc_id = state.parse_account_id(account_id)

    def _active_jobs_for_account():
        return [
            j["id"] for j in state.jobs.values()
            if j.get("shop") == safe_slug
            and (j.get("account_id") or account_store.DEFAULT_ACCOUNT_ID) == acc_id
            and j.get("status") in state.ACTIVE_JOB_STATUSES
        ]

    active_using = _active_jobs_for_account()
    if active_using:
        raise HTTPException(400, f"บัญชีนี้มีคิวจองที่กำลังทำงานอยู่ ({len(active_using)} คิว) กรุณายกเลิกก่อนลบ")

    key = state.acct_key(safe_slug, acc_id)
    if key in state.active_logins:
        await cleanup_login(key)

    # Re-check after awaiting cleanup_login to close TOCTOU window with concurrent job creation
    active_using = _active_jobs_for_account()
    if active_using:
        raise HTTPException(400, f"บัญชีนี้มีคิวจองที่กำลังทำงานอยู่ ({len(active_using)} คิว) กรุณายกเลิกก่อนลบ")

    try:
        account_store.delete_account(safe_slug, acc_id)
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    state.session_cache.pop(key, None)
    shop_data = state.serialize_shop(safe_slug)
    state.broadcast("shop_update", shop_data)
    return {"deleted": True, "shop": shop_data}


@router.post("/api/shops/{slug}/login/start")
async def api_login_start(slug: str, account_id: Optional[str] = Query(default=None)):
    return await start_account_login(slug, account_id or account_store.DEFAULT_ACCOUNT_ID)


@router.post("/api/shops/{slug}/accounts/{account_id}/login/start")
async def api_account_login_start(slug: str, account_id: str):
    return await start_account_login(slug, account_id)


@router.post("/api/shops/{slug}/login/save")
async def api_login_save(slug: str, account_id: Optional[str] = Query(default=None)):
    return await save_active_login(slug, account_id or account_store.DEFAULT_ACCOUNT_ID)


@router.post("/api/shops/{slug}/accounts/{account_id}/login/save")
async def api_account_login_save(slug: str, account_id: str):
    return await save_active_login(slug, account_id)


@router.post("/api/shops/{slug}/login/cancel")
async def api_login_cancel(slug: str, account_id: Optional[str] = Query(default=None)):
    safe_slug = state.require_shop_exists(slug)
    acc_id = state.parse_account_id(account_id)
    await cleanup_login(state.acct_key(safe_slug, acc_id))
    return state.broadcast_shop_session(safe_slug, acc_id, reason="login_cancelled")


@router.post("/api/shops/{slug}/accounts/{account_id}/login/cancel")
async def api_account_login_cancel(slug: str, account_id: str):
    safe_slug = state.require_shop_exists(slug)
    acc_id = state.parse_account_id(account_id)
    await cleanup_login(state.acct_key(safe_slug, acc_id))
    return state.broadcast_shop_session(safe_slug, acc_id, reason="login_cancelled")
