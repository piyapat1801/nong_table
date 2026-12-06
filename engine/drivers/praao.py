"""PRAAO driver — Direct holdSeats Sniper + Smart Conflict Cascade + Heartbeat + Visible Fallback"""
import asyncio
import json
import re
import time
from datetime import date, datetime, timedelta
from typing import Optional
from urllib.parse import quote

from playwright.async_api import async_playwright

from ..booking import SiblingWonError
from ..profile import TZ_THAI
from ..session import get_session_file
from .base import BookingDriver
from .praao_hold import (
    origin_of,
    release_hold,
    sniper_hold_seats,
    start_hold_heartbeat,
    stop_hold_heartbeat,
)
from .praao_seats import (
    is_big_seat,
    is_sofa_seat,
    pick_best_seats,
    rank_seat_candidates,
    seats_capacity,
)

__all__ = [
    "PraaoDriver",
    "is_big_seat",
    "is_sofa_seat",
    "seats_capacity",
    "rank_seat_candidates",
    "pick_best_seats",
]

_STRIP_FULFILL_HEADERS = {"content-encoding", "content-length", "transfer-encoding"}


def sanitize_fulfill_headers(headers: Optional[dict]) -> dict:
    """Strip compression/length headers when fulfilling with modified uncompressed body."""
    if not headers:
        return {"content-type": "application/json; charset=utf-8"}
    out = {
        k: v for k, v in headers.items()
        if str(k).lower() not in _STRIP_FULFILL_HEADERS
    }
    if not any(str(k).lower() == "content-type" for k in out):
        out["content-type"] = "application/json; charset=utf-8"
    return out


class PraaoDriver(BookingDriver):
    def __init__(self, profile, logger, *, account_id: str = "default"):
        super().__init__(profile, logger, account_id=account_id)
        self._last_target_date = None
        self._prewarm_state = None
        self._prewarm_candidates = []
        self._prewarm_plan = None
        self._plans_from_fallback = False

    # ── payload ────────────────────────────────────────────────────────────
    def build_payload(self, name, person, phone, target_date: date, note=None, **options) -> dict:
        suffix = self.p.payload.get("date_time_suffix", "T12:00:00.000Z")
        date_iso = f"{target_date.strftime('%Y-%m-%d')}{suffix}"
        self._last_target_date = target_date
        arrival_time = options.get("arrival_time") or self.p.defaults.get("arrival_time", "20:30")
        seat_override = options.get("seat_override") or []
        strict_seats = bool(options.get("strict_seats", False))

        meta = {"date": ["Date"]}
        if note is None:
            meta["note"] = ["undefined"]
        json_body = {
            "tablePlan": "__pending__",
            "date": date_iso,
            "name": name,
            "person": person,
            "contactPhone": phone,
            "note": note,
            "seatId": [],
        }
        json_body.update(self.p.payload.get("extra", {}))
        return {
            "0": {"json": json_body, "meta": {"values": meta}},
            "_praao": {
                "arrival_time": arrival_time,
                "seat_override": seat_override,
                "strict_seats": strict_seats,
                "chosen_seats": [],
                "chosen_capacity": 0,
                "chosen_tier": "",
                "cascade_preview": [],
                "hold_id": None,
                "hold_expires_at": None,
            },
        }

    # ── live tRPC helper (inside browser context) ──────────────────────────
    async def _fetch_plans_for_date(self, page, target_date: date) -> list:
        suffix = self.p.payload.get("date_time_suffix", "T12:00:00.000Z")
        date_iso = f"{target_date.strftime('%Y-%m-%d')}{suffix}"
        inp = {"0": {"json": {"date": date_iso}, "meta": {"values": {"date": ["Date"]}}}}
        url = f"/api/trpc/table.checkTablePlanDate?batch=1&input={quote(json.dumps(inp, separators=(',', ':')))}"
        try:
            res = await page.evaluate("""async (u) => {
                const ctrl = new AbortController();
                const t = setTimeout(() => ctrl.abort(), 4000);
                try {
                    const r = await fetch(u, { cache: "no-store", signal: ctrl.signal });
                    if (!r.ok) return null;
                    return await r.json();
                } finally {
                    clearTimeout(t);
                }
            }""", url)
            if isinstance(res, list) and res and isinstance(res[0], dict) and "error" not in res[0]:
                plans = ((res[0].get("result") or {}).get("data") or {}).get("json")
                if isinstance(plans, list):
                    return plans
        except Exception:
            pass
        return []

    async def _fetch_map_state(self, page, target_date: date, *, future_layout_fallback: bool = False) -> dict:
        suffix = self.p.payload.get("date_time_suffix", "T12:00:00.000Z")

        async def _fetch_for_date(d: date):
            date_iso = f"{d.strftime('%Y-%m-%d')}{suffix}"
            inp1 = {
                "0": {"json": {"date": date_iso}, "meta": {"values": {"date": ["Date"]}}},
                "1": {"json": {"date": date_iso}, "meta": {"values": {"date": ["Date"]}}},
                "2": {"json": {"date": date_iso}, "meta": {"values": {"date": ["Date"]}}},
            }
            url1 = (
                "/api/trpc/table.getTableZones,table.getTableZonesForbiddenSeats,"
                f"table.checkTablePlanDate?batch=1&input={quote(json.dumps(inp1, separators=(',', ':')))}"
            )
            res1 = await page.evaluate("""async (url) => {
                const r = await fetch(url);
                if (!r.ok) return { _err: `HTTP ${r.status}` };
                return await r.json();
            }""", url1)
            return res1

        def unwrap(item):
            if not isinstance(item, dict) or "error" in item:
                return None
            return (item.get("result") or {}).get("data", {}).get("json")

        res1 = await _fetch_for_date(target_date)
        zones = unwrap(res1[0]) if isinstance(res1, list) and len(res1) >= 1 else []
        forb = unwrap(res1[1]) if isinstance(res1, list) and len(res1) >= 2 else {}
        plans = unwrap(res1[2]) if isinstance(res1, list) and len(res1) >= 3 else []

        used_fallback_date = False
        plans_from_fallback = False
        forb_from_fallback = False

        if (not zones or not plans) and future_layout_fallback:
            # ก่อน 00:00 วันที่เปิดใหม่บางครั้งยังดึง plan ของวันนั้นไม่ได้ → ยืม layout จากพรุ่งนี้
            fb_date = datetime.now(TZ_THAI).date() + timedelta(days=1)
            res_fb = await _fetch_for_date(fb_date)
            if isinstance(res_fb, list) and len(res_fb) >= 3:
                if not zones:
                    zones = unwrap(res_fb[0]) or []
                if not plans:
                    plans = unwrap(res_fb[2]) or []
                    plans_from_fallback = bool(plans)
                if not forb:
                    forb = unwrap(res_fb[1]) or {}
                    forb_from_fallback = bool(forb)
                used_fallback_date = True

        if not zones:
            raise RuntimeError(f"ดึงข้อมูลแผนผัง PRAAO ไม่สำเร็จ: {res1}")

        zone = zones[0]
        zone_id = zone["id"]
        seats = zone.get("seats") or []

        inp2 = {"0": {"json": {"zoneId": zone_id}}}
        url2 = f"/api/trpc/table.getZoneGroups?batch=1&input={quote(json.dumps(inp2, separators=(',', ':')))}"
        res2 = await page.evaluate("""async (url) => {
            const r = await fetch(url);
            if (!r.ok) return [];
            return await r.json();
        }""", url2)
        groups = unwrap(res2[0]) if isinstance(res2, list) and res2 else []

        forbidden_ids = set()
        if isinstance(forb, dict):
            # เฉพาะกรณีที่ forb มาจาก fallback date เท่านั้นที่ข้าม ordered/concert/weekend ของวันอื่น
            keys = (
                ("permanentlyDisabledSeats", "disabledSeats")
                if forb_from_fallback
                else (
                    "orderedSeats",
                    "disabledSeats",
                    "permanentlyDisabledSeats",
                    "concertDisabledSeats",
                    "weekendDisabledSeats",
                )
            )
            for key in keys:
                forbidden_ids.update(forb.get(key) or [])

        return {
            "zone_id": zone_id,
            "seats": seats,
            "forbidden_ids": forbidden_ids,
            "groups": groups or [],
            "plans": plans or [],
            "used_fallback_date": used_fallback_date,
            "plans_from_fallback": plans_from_fallback,
            "forb_from_fallback": forb_from_fallback,
        }

    def _choose_plan(self, plans: list, arrival_time: str) -> dict:
        if not plans:
            raise RuntimeError("ไม่พบตัวเลือกเวลารับโต๊ะ (tablePlan)")
        for pl in plans:
            if pl.get("time") == arrival_time or arrival_time in (pl.get("label") or ""):
                return pl
        self.log.warning("  ⚠️  ไม่พบรอบเวลา %s — ใช้รอบแรก (%s)", arrival_time, plans[0].get("label"))
        return plans[0]

    # ── Direct holdSeats Sniper & Heartbeat wrappers (backwards-compatible methods) ─
    async def _sniper_hold_seats(
        self,
        page,
        candidates: list,
        date_iso: str,
        burst_offsets_ms: list,
        *,
        already_open: bool,
    ) -> dict:
        return await sniper_hold_seats(
            page,
            candidates,
            date_iso,
            burst_offsets_ms,
            already_open=already_open,
        )

    def _start_hold_heartbeat(self, page, hold_id: str) -> asyncio.Task:
        return start_hold_heartbeat(
            page,
            hold_id,
            origin=origin_of(self.p.booking_url),
            logger=self.log,
        )

    async def _release_hold(self, page, hold_id: str):
        await release_hold(page, hold_id, origin=origin_of(self.p.booking_url))

    # ── Seamless Checkout (นำ holdId จริงต่อเข้าหน้าฟอร์ม PRAAO โดยไม่หลุดล็อก) ──
    async def _open_checkout_with_hold(self, page, target_date: date, payload: dict, hold_info: dict):
        pjson = payload["0"]["json"]
        held_seat_ids = set(pjson["seatId"])
        chosen_names = payload["_praao"]["chosen_seats"]
        arrival_time = payload["_praao"].get("arrival_time") or ""
        hold_id = hold_info["holdId"]
        expires_at = hold_info["expiresAt"]
        ttl_secs = hold_info.get("ttlSeconds", 300)

        # 1) Intercept getTableZonesForbiddenSeats (ลบโต๊ะที่เราถือเองออกชั่วคราวให้ UI คลิกได้)
        async def _forb_route(route):
            try:
                resp = await route.fetch()
                raw = await resp.text()
                data = json.loads(raw)
                items = data if isinstance(data, list) else [data]
                for it in items:
                    j = ((it.get("result") or {}).get("data") or {}).get("json")
                    if isinstance(j, dict) and ("orderedSeats" in j or "disabledSeats" in j):
                        for k in ("orderedSeats", "heldSeats"):
                            if isinstance(j.get(k), list):
                                j[k] = [sid for sid in j[k] if sid not in held_seat_ids]
                await route.fulfill(
                    status=resp.status,
                    headers=sanitize_fulfill_headers(resp.headers),
                    body=json.dumps(data, ensure_ascii=False),
                )
            except Exception:
                try:
                    await route.continue_()
                except Exception:
                    pass

        # 2) Intercept table.holdSeats (คืน holdId จริงที่เราชิงมาแล้วแทนที่จะยิงใหม่แล้วชนตัวเอง!)
        async def _hold_route(route):
            body = [{"result": {"data": {"json": {
                "holdId": hold_id,
                "expiresAt": expires_at,
                "ttlSeconds": ttl_secs,
            }}}}]
            try:
                await route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps(body),
                )
            except Exception:
                pass

        await page.route("**/api/trpc/*getTableZonesForbiddenSeats*", _forb_route)
        await page.route("**/api/trpc/*table.holdSeats*", _hold_route)
        try:
            date_str = target_date.strftime("%Y-%m-%d")
            await page.goto(
                f"{self.p.booking_url}?date={date_str}",
                wait_until="domcontentloaded",
                timeout=20000,
            )
            await page.wait_for_selector(self.p.sel("session_ready"), timeout=15000)

            # คลิกโต๊ะที่เราล็อกไว้แล้วบนแผนผัง (zero artificial sleep!)
            for nm in chosen_names:
                seat_loc = page.locator("p.font-medium").filter(
                    has_text=re.compile(rf"^{re.escape(nm)}$")
                ).first
                await seat_loc.wait_for(state="visible", timeout=8000)
                await seat_loc.scroll_into_view_if_needed(timeout=5000)
                await seat_loc.click(timeout=5000)

            # กด "ดำเนินการต่อ" → interceptor จะส่ง holdId จริงให้ React ทันที → เข้าหน้าฟอร์มกรอกข้อมูล
            proceed = page.locator(self.p.sel("proceed")).first
            await proceed.wait_for(state="visible", timeout=8000)
            await proceed.click(timeout=8000)
            await page.wait_for_selector(self.p.sel("name"), timeout=15000)

            # กรอกชื่อ + เบอร์ + หมายเหตุ + รอบเวลารับโต๊ะ
            await page.locator(self.p.sel("name")).fill(pjson["name"])
            await page.locator(self.p.sel("phone")).fill(pjson["contactPhone"])
            if pjson.get("note"):
                try:
                    await page.locator(self.p.sel("note")).fill(pjson["note"])
                except Exception:
                    pass

            # เลือก tablePlan radio โดย match value ก่อน แล้ว fallback ตาม arrival_time text
            radio = page.locator(f'{self.p.sel("plan_radio")}[value="{pjson["tablePlan"]}"]').first
            if await radio.count() > 0:
                try:
                    await radio.click(force=True, timeout=3000)
                except Exception:
                    pass
            elif arrival_time:
                try:
                    radios = await page.locator(self.p.sel("plan_radio")).all()
                    for r in radios:
                        txt = await r.evaluate(
                            "el => (el.closest('label') || el.parentElement)?.innerText || ''"
                        )
                        if arrival_time in txt:
                            await r.click(force=True, timeout=3000)
                            val = await r.get_attribute("value")
                            if val:
                                pjson["tablePlan"] = val
                            break
                except Exception:
                    pass
        finally:
            try:
                await page.unroute("**/api/trpc/*getTableZonesForbiddenSeats*", _forb_route)
            except Exception:
                pass
            try:
                await page.unroute("**/api/trpc/*table.holdSeats*", _hold_route)
            except Exception:
                pass

    def _is_order_success_payload(self, data) -> bool:
        try:
            self.parse_result(data)
            return True
        except Exception:
            return False

    async def _visible_browser_handoff(
        self,
        target_date: date,
        payload: dict,
        hold_info: dict,
        *,
        cancel_retries_event: Optional[asyncio.Event] = None,
    ) -> dict:
        """Fallback: เปิดหน้าต่างเบราว์เซอร์ visible พร้อมกรอกฟอร์ม + คง holdId 5 นาทีให้ผู้ใช้กดยืนยันต่อเอง"""
        if cancel_retries_event is not None and cancel_retries_event.is_set():
            raise SiblingWonError("บัญชีอื่นในกลุ่มจองสำเร็จแล้ว — ข้ามการเปิดเบราว์เซอร์ยืนยัน")

        self.log.warning(
            "  🖥️  ขั้นตอนยืนยันอัตโนมัติติดขัด — กำลังเปิดเบราว์เซอร์ให้คุณยืนยันต่อเอง (ถือโต๊ะ %s ไว้ให้แล้ว 5 นาที!)",
            ", ".join(payload["_praao"]["chosen_seats"]),
        )
        sess = get_session_file(self.p, getattr(self, "account_id", "default"))
        async with async_playwright() as pw:
            vis_browser = await pw.chromium.launch(
                headless=False,
                args=["--disable-blink-features=AutomationControlled"],
            )
            hb_task = None
            try:
                vis_ctx = await vis_browser.new_context(
                    storage_state=str(sess),
                    viewport={"width": 440, "height": 900},
                    user_agent=self.p.user_agent,
                )
                vis_page = await vis_ctx.new_page()
                hb_task = self._start_hold_heartbeat(vis_page, hold_info["holdId"])
                await self._open_checkout_with_hold(vis_page, target_date, payload, hold_info)
                self.log.info("  👆 กรุณากดยืนยัน/ชำระเงินในหน้าต่างเบราว์เซอร์ที่เปิดขึ้น (ระบบรอผลสูงสุด 4.5 นาที)...")

                deadline = time.perf_counter() + 270.0
                last_data = None
                while time.perf_counter() < deadline:
                    if cancel_retries_event is not None and cancel_retries_event.is_set():
                        raise SiblingWonError("บัญชีอื่นในกลุ่มจองสำเร็จแล้ว — ปิดหน้าต่างยืนยันอัตโนมัติ")
                    if vis_page.is_closed():
                        break
                    rem_ms = max(500, int((deadline - time.perf_counter()) * 1000))
                    try:
                        resp = await vis_page.wait_for_event(
                            "response",
                            predicate=lambda r: "table.createTableOrder" in r.url and r.request.method == "POST",
                            timeout=min(rem_ms, 2000),
                        )
                    except Exception:
                        continue
                    try:
                        data = await resp.json()
                    except Exception:
                        continue
                    last_data = data
                    if self._is_order_success_payload(data):
                        return data
                    self.log.warning("  ⚠️  คำสั่งยืนยันยังไม่สำเร็จ — หน้าต่างยังเปิดอยู่เพื่อให้คุณกดยืนยันใหม่ได้")

                if last_data is not None:
                    return last_data
                raise RuntimeError("หมดเวลารอยืนยันในเบราว์เซอร์หรือหน้าต่างถูกปิดก่อนจองสำเร็จ")
            finally:
                await stop_hold_heartbeat(hb_task)
                try:
                    await vis_browser.close()
                except Exception:
                    pass

    # ── prepare ────────────────────────────────────────────────────────────
    async def prepare_form(self, page, payload: dict, target_date: date,
                           *, already_open: bool = True, dry_run: bool = False) -> bool:
        self._last_target_date = target_date
        date_str = target_date.strftime("%Y-%m-%d")
        pjson = payload["0"]["json"]
        meta = payload["_praao"]

        # โหลดหน้า PRAAO (ทั้งก่อน 00:00 และหลัง 00:00) เพื่ออุ่น origin + cookie + ดึงแผนผังมาจัดลำดับไว้ก่อน
        url = f"{self.p.booking_url}?date={date_str}" if (already_open or dry_run) else self.p.booking_url
        await page.goto(url, wait_until="domcontentloaded", timeout=20000)
        await page.wait_for_selector(self.p.sel("session_ready"), timeout=15000)

        state = await self._fetch_map_state(
            page, target_date, future_layout_fallback=(not already_open)
        )
        candidates = rank_seat_candidates(
            seats=state["seats"],
            forbidden_ids=state["forbidden_ids"],
            groups=state["groups"],
            person=pjson["person"],
            target_date=target_date,
            seat_rules=self.p.raw.get("seat_rules", {}),
            seat_override=meta.get("seat_override") or None,
            strict_seats=meta.get("strict_seats", False),
            limit=24,
        )
        plan = self._choose_plan(state["plans"], meta["arrival_time"])

        self._prewarm_state = state
        self._prewarm_candidates = candidates
        self._prewarm_plan = plan
        self._plans_from_fallback = bool(state.get("plans_from_fallback"))

        best = candidates[0]
        pjson["seatId"] = best["seat_ids"]
        pjson["tablePlan"] = plan["value"]
        meta["chosen_seats"] = best["names"]
        meta["chosen_capacity"] = best["capacity"]
        meta["chosen_tier"] = best["tier"]
        meta["cascade_preview"] = [c["names"] for c in candidates[:5]]

        if dry_run:
            avail_count = sum(
                1 for s in state["seats"]
                if s.get("id") not in state["forbidden_ids"] and not s.get("isDisableSeat")
            )
            self.log.info(
                "  🪑 [DRY RUN] เป้าหมาย #1 : %s (รองรับ %d คน · %s)",
                ", ".join(best["names"]), best["capacity"], best["tier"],
            )
            if len(candidates) > 1:
                alts = " → ".join("+".join(c["names"]) for c in candidates[1:5])
                self.log.info("  🔀 [DRY RUN] Cascade สำรอง : %s (ทั้งหมด %d ชุด)", alts, len(candidates))
            elif meta.get("strict_seats"):
                self.log.info("  🔒 [DRY RUN] โหมด strict_seats — ไม่สลับโต๊ะอื่น")
            self.log.info("  ⏰ [DRY RUN] รอบรับโต๊ะ  : %s (%s)", plan.get("label"), plan["value"])
            self.log.info(
                "  📊 [DRY RUN] โต๊ะทั้งหมด %d · ว่าง %d โต๊ะ (ไม่ได้ hold โต๊ะจริง)",
                len(state["seats"]),
                avail_count,
            )
            return False

        self.log.info(
            "  ✓ Pre-warm PRAAO พร้อม — เป้าหมาย #1: %s (รองรับ %d คน · เตรียม Cascade %d ชุด%s)",
            ", ".join(best["names"]), best["capacity"], len(candidates),
            " · strict" if meta.get("strict_seats") else "",
        )
        self.log.info("  ⏰ รอบรับโต๊ะ : %s (%s)", plan.get("label"), plan["value"])
        return False

    # ── shoot (Direct holdSeats Sniper → Heartbeat → Auto-Checkout → Visible Fallback) ──
    async def shoot(
        self,
        page,
        payload: dict,
        pre_clicked: bool,
        parallel: int = 1,
        *,
        clock=None,
        burst_offsets_ms: list = None,
        already_open: bool = True,
        cancel_retries_event: Optional[asyncio.Event] = None,
    ) -> dict:
        if cancel_retries_event is not None and cancel_retries_event.is_set():
            raise SiblingWonError("บัญชีอื่นในกลุ่มจองสำเร็จแล้ว — หยุดก่อนยิงล็อกโต๊ะ")

        target_date = self._last_target_date
        pjson = payload["0"]["json"]
        meta = payload["_praao"]

        if not self._prewarm_candidates or not self._prewarm_plan:
            await self.prepare_form(page, payload, target_date, already_open=True, dry_run=False)

        date_iso = pjson["date"]
        t_shoot = time.perf_counter()

        # ── 1) ยิง table.holdSeats ตรง (<100ms!) พร้อม Staggered Burst & Smart Cascade ──
        hold_res = await self._sniper_hold_seats(
            page,
            self._prewarm_candidates,
            date_iso,
            burst_offsets_ms or self.p.burst_offsets_ms,
            already_open=already_open,
        )
        if not hold_res or not hold_res.get("ok"):
            msg = (hold_res or {}).get("message", "holdSeats ล้มเหลว")
            attempts = (hold_res or {}).get("cascadeAttempts", 1)
            raise RuntimeError(f"ล็อกโต๊ะไม่สำเร็จหลังลอง {attempts} ชุด: {msg}")

        hold_id = hold_res["holdId"]
        chosen = hold_res["chosen"]
        pjson["seatId"] = chosen["seatIds"]
        meta["chosen_seats"] = chosen["names"]
        meta["chosen_capacity"] = chosen["capacity"]
        meta["chosen_tier"] = chosen["tier"]
        meta["hold_id"] = hold_id
        meta["hold_expires_at"] = hold_res["expiresAt"]

        # หาก plan ที่ได้ตอน pre-warm ยืมมาจากวันพรุ่งนี้ → รีเฟรช tablePlan จริงของ target_date หลังล็อกโต๊ะแล้ว
        if self._plans_from_fallback and target_date is not None:
            fresh_plans = await self._fetch_plans_for_date(page, target_date)
            if fresh_plans:
                fresh_plan = self._choose_plan(fresh_plans, meta["arrival_time"])
                self._prewarm_plan = fresh_plan
                self._plans_from_fallback = False
                pjson["tablePlan"] = fresh_plan["value"]

        hold_ms = hold_res.get("holdMs", round((time.perf_counter() - t_shoot) * 1000))
        cascade_attempts = hold_res.get("cascadeAttempts", 1)
        self.log.info(
            "  ⚡ ล็อกโต๊ะสำเร็จใน %dms! → %s (รองรับ %d คน · %s · ลอง %d ชุด · hold 5 นาที)",
            hold_ms, ", ".join(chosen["names"]), chosen["capacity"], chosen["tier"], cascade_attempts,
        )
        for h in hold_res.get("history") or []:
            self.log.info("     ↳ ข้าม %s (%s: %s)", "+".join(h["names"]), h["outcome"], h["msg"][:60])

        # หากบัญชีพี่น้องจองสำเร็จพอดีในจังหวะที่เรากำลังยิง hold → ปล่อย hold ทันทีเพื่อไม่ให้กั๊กโต๊ะ
        if cancel_retries_event is not None and cancel_retries_event.is_set():
            await self._release_hold(page, hold_id)
            raise SiblingWonError("บัญชีอื่นในกลุ่มจองสำเร็จแล้ว — ปล่อย hold อัตโนมัติ")

        # ── 2) เริ่ม heartbeat ต่ออายุ hold ทุก 4.5s + เข้าฟอร์มยืนยันด้วย holdId จริง ──
        hb_task = self._start_hold_heartbeat(page, hold_id)
        handoff_used = False
        order_succeeded = False
        try:
            try:
                await self._open_checkout_with_hold(page, target_date, payload, hold_res)
                await page.locator(self.p.sel("submit_pay")).first.click(timeout=8000)
                await page.wait_for_selector(self.p.sel("captcha_section"), timeout=10000)

                confirm_btn = page.locator(self.p.sel("confirm")).first
                await confirm_btn.wait_for(state="visible", timeout=15000)

                async with page.expect_response(
                    lambda r: "table.createTableOrder" in r.url and r.request.method == "POST",
                    timeout=20000,
                ) as resp_info:
                    await confirm_btn.click(timeout=8000)

                resp = await resp_info.value
                data = await resp.json()
            except SiblingWonError:
                raise
            except Exception as checkout_err:
                if cancel_retries_event is not None and cancel_retries_event.is_set():
                    raise SiblingWonError("บัญชีอื่นในกลุ่มจองสำเร็จแล้ว — ข้าม visible handoff")
                self.log.warning("  ⚠️  checkout อัตโนมัติติดขัด (%s) — สลับเปิดเบราว์เซอร์ visible ให้ยืนยันต่อเอง", checkout_err)
                handoff_used = True
                await stop_hold_heartbeat(hb_task)
                hb_task = None
                data = await self._visible_browser_handoff(
                    target_date, payload, hold_res,
                    cancel_retries_event=cancel_retries_event,
                )

            order_succeeded = self._is_order_success_payload(data)
        finally:
            await stop_hold_heartbeat(hb_task)
            if not order_succeeded:
                await self._release_hold(page, hold_id)

        return {
            "results": [data],
            "okCount": 1,
            "winner": data,
            "_telemetry": {
                "hold_ms": hold_ms,
                "call_ms": hold_res.get("callMs"),
                "cascade_attempts": cascade_attempts,
                "cascade_history": hold_res.get("history") or [],
                "wave_idx": hold_res.get("waveIdx", 0),
                "handoff_used": handoff_used,
            },
        }

    def parse_result(self, resp) -> dict:
        item = resp["winner"] if isinstance(resp, dict) and "winner" in resp else resp
        item = item[0] if isinstance(item, list) else item
        if not isinstance(item, dict):
            raise RuntimeError(f"response ผิดรูป: {item}")
        if "error" in item:
            err = item["error"]
            msg = (err.get("json", {}).get("message")
                   or err.get("message") or str(err))
            raise RuntimeError(msg)
        res = item.get("result")
        data = res.get("data") if isinstance(res, dict) else None
        out = data.get("json") if isinstance(data, dict) else None
        if not isinstance(out, dict):
            raise RuntimeError(f"response ไม่มี result.data.json: {item}")
        return out
