"""PRAAO driver — Direct holdSeats Sniper + Smart Conflict Cascade + Heartbeat + Visible Fallback"""
import asyncio
import json
import math
import re
import time
from datetime import date, datetime, timedelta
from urllib.parse import quote

from playwright.async_api import async_playwright

from ..profile import TZ_THAI
from ..session import get_session_file
from .base import BookingDriver


def is_big_seat(name: str) -> bool:
    u = name.upper()
    return u.startswith("LL") or u.startswith("RR") or u.startswith("VV")


def is_sofa_seat(name: str) -> bool:
    u = name.upper()
    return u.startswith("V")


def seats_capacity(seat_names: list) -> int:
    """คำนวณจำนวนคนสูงสุดตามเงื่อนไขร้าน PRAAO:
    - โต๊ะเล็ก (L/R/V) = 4 คน, โต๊ะใหญ่ (LL/RR/VV) = 6 คน
    - โต๊ะเล็กชนโต๊ะเล็ก (2 โต๊ะ) = 6 คน
    - โต๊ะใหญ่ชนโต๊ะเล็ก = 9 คน
    - โต๊ะใหญ่ชนโต๊ะใหญ่ = 12 คน (เพิ่มใหญ่ +6, เพิ่มเล็ก +3)
    """
    if not seat_names:
        return 0
    n_big = sum(1 for n in seat_names if is_big_seat(n))
    n_small = len(seat_names) - n_big
    if n_big == 0:
        if n_small == 1:
            return 4
        return 6 + 3 * (n_small - 2)
    return 6 * n_big + 3 * n_small


def _dist_to_stage(seat_list: list, stage_center) -> float:
    cx, cy = stage_center
    xs = [s.get("positionX", cx) for s in seat_list]
    ys = [s.get("positionY", cy) for s in seat_list]
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    return math.hypot(mx - cx, my - cy)


def rank_seat_candidates(
    seats: list,
    forbidden_ids: set,
    groups: list,
    person: int,
    target_date: date,
    seat_rules: dict,
    seat_override: list = None,
    strict_seats: bool = False,
    limit: int = 24,
) -> list:
    """จัดอันดับชุดโต๊ะติดกันทั้งหมดที่ว่างและรองรับ >= person (สำหรับ Smart Conflict Cascade)

    Returns: list of {"seats": [seat_dict, ...], "seat_ids": [...], "names": [...], "capacity": int, "tier": str}
    """
    is_weekend = target_date.weekday() in (4, 5)  # ศุกร์-เสาร์
    max_tables = (
        seat_rules.get("max_tables_weekend", 3)
        if is_weekend
        else seat_rules.get("max_tables_weekday", 5)
    )
    stage_center = seat_rules.get("stage_center", [520, 380])

    seat_by_id = {s["id"]: s for s in seats}
    seat_by_name = {s["name"].upper(): s for s in seats}
    avail_ids = {
        s["id"] for s in seats
        if s["id"] not in forbidden_ids and not s.get("isDisableSeat")
    }

    # build group order map from zoneGroups (fallback to seat.groupId/groupOrder)
    group_ordered = {}
    group_order_by_id = {}
    for g in (groups or []):
        gid = g["id"]
        ordered_refs = sorted(g.get("seats", []), key=lambda x: x.get("groupOrder", 0))
        ordered_seats = [seat_by_id[r["id"]] for r in ordered_refs if r["id"] in seat_by_id]
        if ordered_seats:
            group_ordered[gid] = ordered_seats
            for r in ordered_refs:
                group_order_by_id[r["id"]] = (gid, r.get("groupOrder", 0))
    for s in seats:
        gid = s.get("groupId")
        if gid and gid not in group_ordered:
            grp_seats = [x for x in seats if x.get("groupId") == gid]
            grp_seats.sort(key=lambda x: x.get("groupOrder", 0))
            group_ordered[gid] = grp_seats
            for idx, x in enumerate(grp_seats):
                group_order_by_id[x["id"]] = (gid, x.get("groupOrder", idx))

    ranked = []
    seen_sets = set()

    def add_candidate(sl, names, cap, tier):
        key = frozenset(s["id"] for s in sl)
        if key in seen_sets:
            return
        seen_sets.add(key)
        ranked.append({
            "seats": sl,
            "seat_ids": [s["id"] for s in sl],
            "names": names,
            "capacity": cap,
            "tier": tier,
        })

    # ── กรณีผู้ใช้ระบุเลขโต๊ะเอง: ใส่ไว้เป็นอันดับ #1 ─────────────────────────
    override_err = None
    if seat_override:
        chosen = []
        for raw_name in seat_override:
            key = raw_name.strip().upper()
            if not key:
                continue
            s = seat_by_name.get(key)
            if not s:
                override_err = f"ไม่พบโต๊ะ '{raw_name}' ในแผนผังร้าน PRAAO"
                break
            if s["id"] not in avail_ids:
                override_err = f"โต๊ะ '{s['name']}' ถูกจองแล้วหรือไม่เปิดให้จอง"
                break
            chosen.append(s)
        if override_err:
            if strict_seats:
                raise RuntimeError(override_err)
        elif not chosen:
            if strict_seats:
                raise RuntimeError("ยังไม่ได้ระบุเลขโต๊ะ")
        else:
            if len(chosen) > max_tables:
                raise RuntimeError(f"วันดังกล่าวจองได้สูงสุด {max_tables} โต๊ะ/ครั้ง (เลือกมา {len(chosen)})")
            if len(chosen) > 1:
                gids = {group_order_by_id.get(s["id"], (None, -1))[0] for s in chosen}
                if len(gids) != 1 or None in gids:
                    raise RuntimeError("โต๊ะที่ระบุไม่ได้อยู่กลุ่มเดียวกัน — ร้านไม่อนุญาตให้จองข้ามกลุ่ม")
                orders = sorted(group_order_by_id[s["id"]][1] for s in chosen)
                if orders[-1] - orders[0] + 1 != len(orders) or len(set(orders)) != len(orders):
                    raise RuntimeError("ต้องเลือกโต๊ะเรียงติดกันในกลุ่ม ห้ามเว้น")
            names = [s["name"] for s in chosen]
            add_candidate(chosen, names, seats_capacity(names), "ระบุเอง")
            if strict_seats:
                return ranked

    # ── ฟังก์ชันหาชุดโต๊ะติดกันทั้งหมดใน 1 กลุ่มที่รองรับ >= person ───────────────
    def valid_slices(ordered_seats):
        found = []
        n = len(ordered_seats)
        for i in range(n):
            for length in range(1, min(max_tables, n - i) + 1):
                sl = ordered_seats[i:i + length]
                if not all(s["id"] in avail_ids for s in sl):
                    break
                names = [s["name"] for s in sl]
                cap = seats_capacity(names)
                if cap >= person:
                    found.append((sl, names, cap))
        return found

    # ── Tier 1: โซนหน้าเวที/กลุ่มโปรดตามรูป ────────────────────────────────────
    preferred_groups = seat_rules.get("preferred_groups", [])
    pref_candidates = []
    seen_gids = set()

    for pref_idx, name_list in enumerate(preferred_groups):
        want = {nm.upper() for nm in name_list}
        matched_gid = None
        for nm in name_list:
            s = seat_by_name.get(nm.upper())
            if s and s.get("groupId"):
                matched_gid = s["groupId"]
                break
        if matched_gid and matched_gid in group_ordered:
            seen_gids.add(matched_gid)
            ordered = group_ordered[matched_gid]
            for sl, names, cap in valid_slices(ordered):
                in_want = sum(1 for nm in names if nm.upper() in want)
                if in_want == 0:
                    continue
                excess = cap - person
                price = sum(s.get("price", 0) for s in sl)
                dist = _dist_to_stage(sl, stage_center)
                pref_candidates.append(((excess, len(sl), pref_idx, price, dist), sl, names, cap))
        else:
            for nm in name_list:
                s = seat_by_name.get(nm.upper())
                if s and s["id"] in avail_ids:
                    cap = seats_capacity([s["name"]])
                    if cap >= person:
                        excess = cap - person
                        dist = _dist_to_stage([s], stage_center)
                        pref_candidates.append(((excess, 1, pref_idx, s.get("price", 0), dist), [s], [s["name"]], cap))

    pref_candidates.sort(key=lambda x: x[0])
    for _, sl, names, cap in pref_candidates:
        add_candidate(sl, names, cap, "โซนหน้าเวที (โปรด)")
        if len(ranked) >= limit:
            return ranked

    # ── Tier 2: ขยายไปหาโซนใกล้เคียง (ฝั่งซ้าย/ฝั่งขวา) ────────────────────────
    if seat_rules.get("fallback_any_group", True):
        exclude_sofa = seat_rules.get("exclude_sofa_in_fallback", True)
        fb_candidates = []

        for gid, ordered in group_ordered.items():
            if gid in seen_gids:
                continue
            if exclude_sofa and any(is_sofa_seat(s["name"]) for s in ordered):
                continue
            for sl, names, cap in valid_slices(ordered):
                excess = cap - person
                dist = _dist_to_stage(sl, stage_center)
                price = sum(s.get("price", 0) for s in sl)
                fb_candidates.append(((excess, len(sl), dist, price), sl, names, cap))

        for s in seats:
            if s.get("groupId") or s["id"] not in avail_ids:
                continue
            if exclude_sofa and is_sofa_seat(s["name"]):
                continue
            cap = seats_capacity([s["name"]])
            if cap >= person:
                dist = _dist_to_stage([s], stage_center)
                fb_candidates.append(((cap - person, 1, dist, s.get("price", 0)), [s], [s["name"]], cap))

        fb_candidates.sort(key=lambda x: x[0])
        for _, sl, names, cap in fb_candidates:
            add_candidate(sl, names, cap, "โซนใกล้เคียง (สำรอง)")
            if len(ranked) >= limit:
                return ranked

    if not ranked:
        if override_err:
            raise RuntimeError(override_err)
        raise RuntimeError(
            f"ไม่พบชุดโต๊ะติดกันที่ว่างสำหรับ {person} คน (จำกัดสูงสุด {max_tables} โต๊ะ/ครั้ง)"
        )
    return ranked


def pick_best_seats(
    seats: list,
    forbidden_ids: set,
    groups: list,
    person: int,
    target_date: date,
    seat_rules: dict,
    seat_override: list = None,
    strict_seats: bool = False,
) -> dict:
    """เลือกชุดโต๊ะที่ดีที่สุดอันดับ #1 (backwards-compatible สำหรับ server.py)"""
    ranked = rank_seat_candidates(
        seats=seats,
        forbidden_ids=forbidden_ids,
        groups=groups,
        person=person,
        target_date=target_date,
        seat_rules=seat_rules,
        seat_override=seat_override,
        strict_seats=strict_seats,
        limit=1,
    )
    return ranked[0]


class PraaoDriver(BookingDriver):
    def __init__(self, profile, logger):
        super().__init__(profile, logger)
        self._last_target_date = None
        self._prewarm_state = None
        self._prewarm_candidates = []
        self._prewarm_plan = None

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
        if (not zones or not plans) and future_layout_fallback:
            # ก่อน 00:00 วันที่เปิดใหม่บางครั้งยังดึง plan ของวันนั้นไม่ได้ → ยืม layout จากพรุ่งนี้
            fb_date = datetime.now(TZ_THAI).date() + timedelta(days=1)
            res_fb = await _fetch_for_date(fb_date)
            if isinstance(res_fb, list) and len(res_fb) >= 3:
                zones = zones or (unwrap(res_fb[0]) or [])
                plans = plans or (unwrap(res_fb[2]) or [])
                if not forb:
                    forb = unwrap(res_fb[1]) or {}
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
            # ถ้าใช้ fallback date สำหรับอนาคตที่ยังไม่เปิด ห้ามเอา orderedSeats ของวันอื่นมาตัดออก
            keys = (
                ("permanentlyDisabledSeats", "disabledSeats")
                if used_fallback_date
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
        }

    def _choose_plan(self, plans: list, arrival_time: str) -> dict:
        if not plans:
            raise RuntimeError("ไม่พบตัวเลือกเวลารับโต๊ะ (tablePlan)")
        for pl in plans:
            if pl.get("time") == arrival_time or arrival_time in (pl.get("label") or ""):
                return pl
        self.log.warning("  ⚠️  ไม่พบรอบเวลา %s — ใช้รอบแรก (%s)", arrival_time, plans[0].get("label"))
        return plans[0]

    # ── Direct holdSeats Sniper + Smart Staggered Burst + Conflict Cascade ──
    async def _sniper_hold_seats(
        self,
        page,
        candidates: list,
        date_iso: str,
        burst_offsets_ms: list,
        *,
        already_open: bool,
    ) -> dict:
        """ยิง POST /api/trpc/table.holdSeats?batch=1 ตรงจาก browser context

        - Wave แรกยิงคร่อมเส้นเวลา (Staggered Burst) เช่น [0, 25, 55, 95]ms สำหรับชุดโต๊ะอันดับ #1
        - ถ้าติด conflict (`conflictingSeatIds`) → ตัดโต๊ะที่ชนใน <1ms แล้ว Cascade ยิงชุดถัดไปทันที
        - ถ้าได้ holdId ซ้ำจากนัดอื่นใน burst เดียวกัน → auto-release ทันทีไม่ให้ค้างสิทธิ์
        """
        raw_offsets = sorted(int(x) for x in (burst_offsets_ms or [0]))
        if already_open or len(raw_offsets) <= 1:
            rel_delays = [0]
        else:
            base = raw_offsets[0]
            rel_delays = [max(0, x - base) for x in raw_offsets]

        cand_payload = [
            {
                "seatIds": c["seat_ids"],
                "names": c["names"],
                "capacity": c["capacity"],
                "tier": c["tier"],
            }
            for c in candidates[:20]
        ]

        res = await page.evaluate("""async ({ candidates, dateIso, relDelays, alreadyOpen }) => {
            const tStart = performance.now();
            const holdUrl = "/api/trpc/table.holdSeats?batch=1";
            const releaseUrl = "/api/trpc/table.releaseSeats?batch=1";

            const releaseQuiet = (holdId) => {
                if (!holdId) return;
                fetch(releaseUrl, {
                    method: "POST",
                    headers: { "content-type": "application/json" },
                    body: JSON.stringify({ "0": { json: { holdId } } }),
                }).catch(() => {});
            };

            const callHold = async (seatIds) => {
                const p0 = performance.now();
                try {
                    const r = await fetch(holdUrl, {
                        method: "POST",
                        headers: { "content-type": "application/json" },
                        body: JSON.stringify({
                            "0": {
                                json: { seatIds, date: dateIso },
                                meta: { values: { date: ["Date"] } },
                            },
                        }),
                    });
                    const text = await r.text();
                    let data = null;
                    try { data = JSON.parse(text); } catch { data = { _raw: text }; }
                    const item = Array.isArray(data) ? data[0] : data;
                    const dur = performance.now() - p0;
                    if (item && item.result && item.result.data && item.result.data.json && item.result.data.json.holdId) {
                        const j = item.result.data.json;
                        return { ok: true, holdId: j.holdId, expiresAt: j.expiresAt, ttlSeconds: j.ttlSeconds || 300, ms: dur };
                    }
                    const errObj = (item && item.error) || {};
                    const errJson = errObj.json || errObj;
                    const errData = errJson.data || {};
                    const msg = errJson.message || `HTTP ${r.status}`;
                    const conflicts = Array.isArray(errData.conflictingSeatIds) ? errData.conflictingSeatIds : [];
                    return { ok: false, status: r.status, message: String(msg), conflicts, ms: dur };
                } catch (e) {
                    return { ok: false, status: 0, message: String(e), conflicts: [], ms: performance.now() - p0 };
                }
            };

            const isNotOpenError = (msg) => {
                const m = (msg || "").toLowerCase();
                return (
                    m.includes("ยังไม่เปิด") ||
                    m.includes("ยังไม่สามารถ") ||
                    m.includes("ยังไม่ถึงเวลา") ||
                    m.includes("not open") ||
                    m.includes("before open") ||
                    m.includes("advance")
                );
            };

            const isConflictError = (r) => {
                if (r.conflicts && r.conflicts.length > 0) return true;
                const m = (r.message || "").toLowerCase();
                return (
                    m.includes("ถูกจอง") ||
                    m.includes("ไม่ว่าง") ||
                    m.includes("กำลังทำรายการ") ||
                    m.includes("conflict") ||
                    m.includes("held") ||
                    m.includes("already") ||
                    m.includes("occupied") ||
                    m.includes("unavailable") ||
                    r.status === 409
                );
            };

            const conflicted = new Set();
            const history = [];

            // ── Wave 1: Smart Staggered Burst สำหรับ Candidate #0 ──────────────
            const first = candidates[0];
            const runWave = (cand, delays) => new Promise((resolve) => {
                let done = false;
                let pending = delays.length;
                const timers = [];
                let firstConflict = null;
                let lastErr = null;
                const extraHolds = [];

                const finish = (val) => {
                    if (done) return;
                    done = true;
                    for (const t of timers) clearTimeout(t);
                    resolve(val);
                };

                delays.forEach((delay, waveIdx) => {
                    const tid = setTimeout(async () => {
                        if (done) {
                            pending -= 1;
                            return;
                        }
                        const r = await callHold(cand.seatIds);
                        pending -= 1;
                        if (r.ok) {
                            if (!done) {
                                finish({ won: true, hold: r, waveIdx });
                            } else {
                                extraHolds.push(r.holdId);
                                releaseQuiet(r.holdId);
                            }
                            return;
                        }
                        lastErr = r;
                        if (isConflictError(r) && !firstConflict) {
                            firstConflict = r;
                            // โต๊ะนี้โดนชิงแล้วจริงๆ → จบ wave ทันทีเพื่อ cascade ต่อไม่เสียเวลา
                            finish({ won: false, conflict: r, lastErr: r, waveIdx });
                            return;
                        }
                        if (pending <= 0 && !done) {
                            finish({ won: false, conflict: firstConflict, lastErr, waveIdx });
                        }
                    }, delay);
                    timers.push(tid);
                });
            });

            let waveRes = await runWave(first, relDelays);

            // ถ้า wave แรกทุกนัดยังโดน "ยังไม่เปิด" (กรณี clock offset คลาดนิดหน่อย) → poll ถี่ 40ms ต่ออีกสูงสุด 1.5s
            if (!waveRes.won && !waveRes.conflict && !alreadyOpen && waveRes.lastErr && isNotOpenError(waveRes.lastErr.message)) {
                history.push({ names: first.names, outcome: "early", msg: waveRes.lastErr.message });
                const pollDeadline = performance.now() + 1500;
                while (performance.now() < pollDeadline) {
                    await new Promise(r => setTimeout(r, 40));
                    const r = await callHold(first.seatIds);
                    if (r.ok) {
                        waveRes = { won: true, hold: r, waveIdx: 99 };
                        break;
                    }
                    waveRes.lastErr = r;
                    if (isConflictError(r)) {
                        waveRes.conflict = r;
                        break;
                    }
                    if (!isNotOpenError(r.message)) {
                        break;
                    }
                }
            }

            if (waveRes.won) {
                return {
                    ok: true,
                    holdId: waveRes.hold.holdId,
                    expiresAt: waveRes.hold.expiresAt,
                    ttlSeconds: waveRes.hold.ttlSeconds,
                    chosen: first,
                    candidateIndex: 0,
                    waveIdx: waveRes.waveIdx,
                    holdMs: Math.round(performance.now() - tStart),
                    callMs: Math.round(waveRes.hold.ms),
                    cascadeAttempts: 1,
                    history,
                };
            }

            // บันทึก conflict ของ Candidate #0
            const c0Err = waveRes.conflict || waveRes.lastErr || { message: "unknown error", conflicts: [] };
            history.push({ names: first.names, outcome: "conflict", msg: c0Err.message });
            if (c0Err.conflicts && c0Err.conflicts.length > 0) {
                for (const id of c0Err.conflicts) conflicted.add(id);
            } else {
                for (const id of first.seatIds) conflicted.add(id);
            }

            // ── Smart Conflict Cascade: ไล่ยิงแคนดิเดตที่ไม่ชนใน <1ms ──────────────
            let attempts = 1;
            let lastCascadeErr = c0Err;
            for (let idx = 1; idx < candidates.length && attempts < 14; idx++) {
                const cand = candidates[idx];
                if (cand.seatIds.some(id => conflicted.has(id))) {
                    continue;
                }
                attempts += 1;
                const r = await callHold(cand.seatIds);
                if (r.ok) {
                    return {
                        ok: true,
                        holdId: r.holdId,
                        expiresAt: r.expiresAt,
                        ttlSeconds: r.ttlSeconds,
                        chosen: cand,
                        candidateIndex: idx,
                        waveIdx: 0,
                        holdMs: Math.round(performance.now() - tStart),
                        callMs: Math.round(r.ms),
                        cascadeAttempts: attempts,
                        history,
                    };
                }
                lastCascadeErr = r;
                history.push({ names: cand.names, outcome: "conflict", msg: r.message });
                if (r.conflicts && r.conflicts.length > 0) {
                    for (const id of r.conflicts) conflicted.add(id);
                } else {
                    for (const id of cand.seatIds) conflicted.add(id);
                }
                if (!isConflictError(r) && !isNotOpenError(r.message)) {
                    break;
                }
            }

            return {
                ok: false,
                message: (lastCascadeErr && lastCascadeErr.message) || "ไม่สามารถล็อกโต๊ะได้",
                holdMs: Math.round(performance.now() - tStart),
                cascadeAttempts: attempts,
                history,
            };
        }""", {
            "candidates": cand_payload,
            "dateIso": date_iso,
            "relDelays": rel_delays,
            "alreadyOpen": already_open,
        })
        return res

    # ── Heartbeat keep-alive สำหรับ holdId (5 นาที) ───────────────────────────
    def _start_hold_heartbeat(self, page, hold_id: str) -> asyncio.Task:
        async def _beat():
            while True:
                await asyncio.sleep(4.5)
                try:
                    if page.is_closed():
                        return
                    await page.evaluate("""async (holdId) => {
                        await fetch("/api/trpc/table.refreshSeatHold?batch=1", {
                            method: "POST",
                            headers: { "content-type": "application/json" },
                            body: JSON.stringify({ "0": { json: { holdId } } }),
                        });
                    }""", hold_id)
                except asyncio.CancelledError:
                    return
                except Exception:
                    return

        return asyncio.create_task(_beat())

    async def _release_hold(self, page, hold_id: str):
        if not hold_id:
            return
        try:
            await page.evaluate("""async (holdId) => {
                await fetch("/api/trpc/table.releaseSeats?batch=1", {
                    method: "POST",
                    headers: { "content-type": "application/json" },
                    body: JSON.stringify({ "0": { json: { holdId } } }),
                });
            }""", hold_id)
        except Exception:
            pass

    # ── Seamless Checkout (นำ holdId จริงต่อเข้าหน้าฟอร์ม PRAAO โดยไม่หลุดล็อก) ──
    async def _open_checkout_with_hold(self, page, target_date: date, payload: dict, hold_info: dict):
        pjson = payload["0"]["json"]
        held_seat_ids = set(pjson["seatId"])
        chosen_names = payload["_praao"]["chosen_seats"]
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
                    headers=resp.headers,
                    body=json.dumps(data, ensure_ascii=False),
                )
            except Exception:
                await route.continue_()

        # 2) Intercept table.holdSeats (คืน holdId จริงที่เราชิงมาแล้วแทนที่จะยิงใหม่แล้วชนตัวเอง!)
        async def _hold_route(route):
            body = [{"result": {"data": {"json": {
                "holdId": hold_id,
                "expiresAt": expires_at,
                "ttlSeconds": ttl_secs,
            }}}}]
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(body),
            )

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

            radio = page.locator(f'{self.p.sel("plan_radio")}[value="{pjson["tablePlan"]}"]').first
            if await radio.count() > 0:
                try:
                    await radio.click(force=True, timeout=3000)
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

    async def _visible_browser_handoff(self, target_date: date, payload: dict, hold_info: dict) -> dict:
        """Fallback: เปิดหน้าต่างเบราว์เซอร์ visible พร้อมกรอกฟอร์ม + คง holdId 5 นาทีให้ผู้ใช้กดยืนยันต่อเอง"""
        self.log.warning("  🖥️  ขั้นตอนยืนยันอัตโนมัติติดขัด — กำลังเปิดเบราว์เซอร์ให้คุณยืนยันต่อเอง (ถือโต๊ะ %s ไว้ให้แล้ว 5 นาที!)",
                         ", ".join(payload["_praao"]["chosen_seats"]))
        sess = get_session_file(self.p, getattr(self, "account_id", None))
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

                resp = await vis_page.wait_for_event(
                    "response",
                    predicate=lambda r: "table.createTableOrder" in r.url and r.request.method == "POST",
                    timeout=270000,
                )
                data = await resp.json()
                return data
            finally:
                if hb_task:
                    hb_task.cancel()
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

        best = candidates[0]
        pjson["seatId"] = best["seat_ids"]
        pjson["tablePlan"] = plan["value"]
        meta["chosen_seats"] = best["names"]
        meta["chosen_capacity"] = best["capacity"]
        meta["chosen_tier"] = best["tier"]
        meta["cascade_preview"] = [c["names"] for c in candidates[:5]]

        if dry_run:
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
                len(state["seats"]) - len(state["forbidden_ids"]),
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
    ) -> dict:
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

        chosen = hold_res["chosen"]
        pjson["seatId"] = chosen["seatIds"]
        meta["chosen_seats"] = chosen["names"]
        meta["chosen_capacity"] = chosen["capacity"]
        meta["chosen_tier"] = chosen["tier"]
        meta["hold_id"] = hold_res["holdId"]
        meta["hold_expires_at"] = hold_res["expiresAt"]

        hold_ms = hold_res.get("holdMs", round((time.perf_counter() - t_shoot) * 1000))
        cascade_attempts = hold_res.get("cascadeAttempts", 1)
        self.log.info(
            "  ⚡ ล็อกโต๊ะสำเร็จใน %dms! → %s (รองรับ %d คน · %s · ลอง %d ชุด · hold 5 นาที)",
            hold_ms, ", ".join(chosen["names"]), chosen["capacity"], chosen["tier"], cascade_attempts,
        )
        for h in hold_res.get("history") or []:
            self.log.info("     ↳ ข้าม %s (%s: %s)", "+".join(h["names"]), h["outcome"], h["msg"][:60])

        # ── 2) เริ่ม heartbeat ต่ออายุ hold ทุก 4.5s + เข้าฟอร์มยืนยันด้วย holdId จริง ──
        hb_task = self._start_hold_heartbeat(page, hold_res["holdId"])
        handoff_used = False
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
            except Exception as checkout_err:
                self.log.warning("  ⚠️  checkout อัตโนมัติติดขัด (%s) — สลับเปิดเบราว์เซอร์ visible ให้ยืนยันต่อเอง", checkout_err)
                handoff_used = True
                hb_task.cancel()
                data = await self._visible_browser_handoff(target_date, payload, hold_res)
        finally:
            hb_task.cancel()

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
