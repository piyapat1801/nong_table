"""Shop listing, config patching, and PRAAO live seatmap endpoints."""
import asyncio
import json
import logging
import time
import urllib.request
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from playwright.async_api import async_playwright

from app import state
from app.schemas import ShopConfigPatch
from engine import accounts as account_store
from engine import booking as booking_engine
from engine.drivers.praao import PraaoDriver, pick_best_seats
from engine.profile import TZ_THAI
from engine.session import get_session_file
from engine.storage import resolve_shop_file, write_json_atomic

router = APIRouter()


@router.get("/api/shops")
async def list_shops():
    return {
        "now": datetime.now(TZ_THAI).isoformat(),
        "shops": [state.serialize_shop(s) for s in state.list_shop_slugs()],
        "random_names": state.RANDOM_NAMES,
    }


@router.patch("/api/shops/{slug}/config")
async def api_patch_shop_config(slug: str, body: ShopConfigPatch):
    safe_slug = state.require_shop_exists(slug)
    path = resolve_shop_file(safe_slug)
    data = json.loads(path.read_text(encoding="utf-8"))
    if body.phone is not None:
        data.setdefault("defaults", {})["phone"] = body.phone.strip()
    if body.prewarm_secs is not None:
        data.setdefault("timing", {})["prewarm_secs"] = body.prewarm_secs
    if body.fire_margin_ms is not None:
        data.setdefault("timing", {})["fire_margin_ms"] = body.fire_margin_ms
    if body.rtt_lead is not None:
        data.setdefault("timing", {})["rtt_lead"] = body.rtt_lead
    if body.block_assets is not None:
        data.setdefault("timing", {})["block_assets"] = body.block_assets
    if body.resync_before_secs is not None:
        data.setdefault("timing", {})["resync_before_secs"] = body.resync_before_secs
    if body.burst_offsets_ms is not None:
        cleaned = sorted(max(-500, min(2000, int(x))) for x in body.burst_offsets_ms[:8])
        if cleaned:
            data.setdefault("timing", {})["burst_offsets_ms"] = cleaned
    if body.parallel_shots is not None:
        data["parallel_shots"] = body.parallel_shots
    if body.max_retries is not None:
        data["max_retries"] = body.max_retries

    write_json_atomic(path, data)
    shop_data = state.serialize_shop(safe_slug)
    state.broadcast("shop_update", shop_data)
    return shop_data


def _download_floor_image_sync(url: str) -> None:
    if not url:
        return
    state.LOGS_DIR.mkdir(exist_ok=True)
    if state.FLOOR_CACHE.exists() and state.FLOOR_CACHE.stat().st_size > 10000:
        return
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = r.read()
        if data:
            tmp = state.FLOOR_CACHE.with_suffix(".png.tmp")
            tmp.write_bytes(data)
            tmp.replace(state.FLOOR_CACHE)
    except Exception:
        pass


async def _ensure_floor_image_async(url: str) -> None:
    if not url:
        return
    if state.FLOOR_CACHE.exists() and state.FLOOR_CACHE.stat().st_size > 10000:
        return
    async with state.get_floor_lock():
        if state.FLOOR_CACHE.exists() and state.FLOOR_CACHE.stat().st_size > 10000:
            return
        await asyncio.to_thread(_download_floor_image_sync, url)


def _prune_seatmap_cache(now_ts: float) -> None:
    stale = [k for k, v in state.seatmap_cache.items() if now_ts - v["ts"] > 600]
    for k in stale:
        state.seatmap_cache.pop(k, None)
    if len(state.seatmap_cache) > 30:
        oldest = sorted(state.seatmap_cache.items(), key=lambda kv: kv[1]["ts"])[: len(state.seatmap_cache) - 30]
        for k, _ in oldest:
            state.seatmap_cache.pop(k, None)


@router.get("/api/shops/praao/floor-image")
async def api_praao_floor_image():
    if not state.FLOOR_CACHE.exists():
        summary = state.LOGS_DIR / "praao-api-summary.json"
        if summary.exists():
            try:
                d = json.loads(summary.read_text(encoding="utf-8"))
                img = (d.get("trpc", {}).get("table.getTableZones") or [{}])[0].get("image")
                await _ensure_floor_image_async(img)
            except Exception:
                pass
    if not state.FLOOR_CACHE.exists():
        raise HTTPException(404, "ยังไม่มีรูปแผนผังร้าน กรุณากดรีเฟรชผังโต๊ะ")
    return FileResponse(state.FLOOR_CACHE, media_type="image/png")


@router.get("/api/shops/praao/seatmap")
async def api_praao_seatmap(
    target_date: str = Query(..., alias="date"),
    person: int = Query(default=10, ge=1, le=30),
    refresh: int = Query(default=0),
    account_id: Optional[str] = Query(default=None),
):
    profile = state.load_shop_profile("praao")
    used_acc_id = state.parse_account_id(account_id)
    sess = get_session_file(profile, used_acc_id)
    if not sess.exists() and not account_id:
        for acc in account_store.list_accounts("praao"):
            cand = get_session_file(profile, acc["id"])
            if cand.exists():
                sess = cand
                used_acc_id = acc["id"]
                break
    if not sess.exists():
        raise HTTPException(400, "ยังไม่ได้ Login ร้าน PRAAO กรุณากด Login LINE ก่อน")

    try:
        td = datetime.strptime(target_date, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(400, "รูปแบบวันที่ต้องเป็น YYYY-MM-DD")

    lock = state.get_lock(state.seatmap_locks, target_date)
    async with lock:
        now_ts = time.time()
        _prune_seatmap_cache(now_ts)
        cached = state.seatmap_cache.get(target_date)
        if cached and not refresh and (now_ts - cached["ts"] < 25):
            map_state = cached["state"]
            fetched_at_iso = cached.get("fetched_at") or datetime.now(TZ_THAI).isoformat()
            from_cache = True
        else:
            log = logging.getLogger("seatmap.praao")
            drv = PraaoDriver(profile, log)
            async with async_playwright() as p:
                browser = await p.chromium.launch(
                    headless=True,
                    args=["--disable-blink-features=AutomationControlled"],
                )
                try:
                    ctx = await browser.new_context(
                        storage_state=str(sess), **profile.ctx_opts()
                    )
                    page = await ctx.new_page()
                    await booking_engine.install_asset_blocker(page, enabled=profile.block_assets)
                    try:
                        await page.goto(
                            f"{profile.booking_url}?date={target_date}",
                            wait_until="domcontentloaded",
                            timeout=20000,
                        )
                    except Exception as nav_err:
                        raise HTTPException(504, f"เชื่อมต่อหน้าแผนผัง PRAAO ไม่สำเร็จชั่วคราว: {nav_err}")

                    # Verify NextAuth session first so hidden forms/slow loads don't falsely mark session expired
                    auth_state = None
                    try:
                        auth_state = await page.evaluate("""async () => {
                            try {
                                const r = await fetch('/api/auth/session', { cache: 'no-store' });
                                if (!r.ok) return null;
                                const d = await r.json();
                                return !!(d && d.user);
                            } catch { return null; }
                        }""")
                    except Exception:
                        auth_state = None

                    if auth_state is False:
                        state.session_cache[state.acct_key("praao", used_acc_id)] = {
                            "valid": False,
                            "checked_at": datetime.now(TZ_THAI).isoformat(),
                        }
                        state.broadcast_shop_session("praao", used_acc_id, reason="seatmap")
                        raise HTTPException(401, "Session ของ PRAAO หมดอายุ กรุณากด Login LINE ใหม่")

                    ready_sel = profile.selectors.get("session_ready") or profile.sel("name")
                    try:
                        await page.wait_for_selector(ready_sel, timeout=10000)
                    except Exception:
                        url_l = page.url.lower()
                        is_login_redir = any(k in url_l for k in ("/auth", "login", "signin", "sign-in", "line.me"))
                        if is_login_redir or auth_state is None:
                            state.session_cache[state.acct_key("praao", used_acc_id)] = {
                                "valid": False,
                                "checked_at": datetime.now(TZ_THAI).isoformat(),
                            }
                            state.broadcast_shop_session("praao", used_acc_id, reason="seatmap")
                            raise HTTPException(401, "Session ของ PRAAO หมดอายุ กรุณากด Login LINE ใหม่")
                        raise HTTPException(504, "หน้าแผนผัง PRAAO โหลดช้ากว่าปกติ กรุณากดรีเฟรชใหม่อีกครั้ง")

                    map_state = await drv._fetch_map_state(page, td)
                    floor_url = await page.evaluate("""() => {
                        const img = document.querySelector('img[src*="rdcw"], img[src*="barism"]');
                        return img ? img.src : '';
                    }""")
                    if floor_url:
                        await _ensure_floor_image_async(floor_url)
                    fetched_at_iso = datetime.now(TZ_THAI).isoformat()
                    state.seatmap_cache[target_date] = {
                        "ts": time.time(),
                        "state": map_state,
                        "fetched_at": fetched_at_iso,
                    }
                    state.session_cache[state.acct_key("praao", used_acc_id)] = {
                        "valid": True,
                        "checked_at": fetched_at_iso,
                    }
                    state.broadcast_shop_session("praao", used_acc_id, reason="seatmap")
                    from_cache = False
                finally:
                    await browser.close()

    seat_rules = profile.raw.get("seat_rules", {})
    is_weekend = td.weekday() in (4, 5)
    max_tables = seat_rules.get("max_tables_weekend", 3) if is_weekend else seat_rules.get("max_tables_weekday", 5)

    recommended = None
    rec_error = None
    try:
        pick = pick_best_seats(
            seats=map_state["seats"],
            forbidden_ids=map_state["forbidden_ids"],
            groups=map_state["groups"],
            person=person,
            target_date=td,
            seat_rules=seat_rules,
        )
        recommended = {
            "names": pick["names"],
            "seat_ids": [s["id"] for s in pick["seats"]],
            "capacity": pick["capacity"],
            "tier": pick["tier"],
        }
    except RuntimeError as e:
        rec_error = str(e)

    order_map = {}
    for g in map_state["groups"]:
        for ref in g.get("seats", []):
            order_map[ref["id"]] = (g["id"], ref.get("groupOrder", 0))

    forbidden = map_state["forbidden_ids"]
    seats_out = []
    avail_count = 0
    for s in map_state["seats"]:
        sid = s["id"]
        is_forb = sid in forbidden or bool(s.get("isDisableSeat"))
        if not is_forb:
            avail_count += 1
        gid, gord = order_map.get(sid, (s.get("groupId"), s.get("groupOrder", 0)))
        seats_out.append({
            "id": sid,
            "name": s["name"],
            "x": s.get("positionX", 0),
            "y": s.get("positionY", 0),
            "w": s.get("width", 26),
            "h": s.get("height", 26),
            "rotation": s.get("rotation", 0),
            "shape": s.get("shape", "circle"),
            "price": s.get("price", 0),
            "groupId": gid,
            "groupOrder": gord,
            "available": not is_forb,
        })

    return {
        "date": target_date,
        "person": person,
        "is_weekend": is_weekend,
        "max_tables": max_tables,
        "total_seats": len(seats_out),
        "available_seats": avail_count,
        "floor_image": "/api/shops/praao/floor-image",
        "seats": seats_out,
        "plans": map_state["plans"],
        "recommended": recommended,
        "recommended_error": rec_error,
        "fetched_at": fetched_at_iso,
        "cached": from_cache,
    }
