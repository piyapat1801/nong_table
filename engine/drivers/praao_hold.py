"""PRAAO hold sniper, resilient hold heartbeat, and hold release helpers."""
from __future__ import annotations

import asyncio
from typing import Optional
from urllib.parse import urlparse


def origin_of(url: str) -> str:
    parsed = urlparse(url or "")
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return ""


async def sniper_hold_seats(
    page,
    candidates: list,
    date_iso: str,
    burst_offsets_ms: list,
    *,
    already_open: bool,
    request_timeout_ms: int = 4000,
) -> dict:
    """ยิง POST /api/trpc/table.holdSeats?batch=1 ตรงจาก browser context

    - Wave แรกยิงคร่อมเส้นเวลา (Staggered Burst) เช่น [0, 25, 55, 95]ms สำหรับชุดโต๊ะอันดับ #1
    - ใช้ AbortController จำกัดเวลาต่อ request ป้องกันการค้าง
    - ถ้าติด conflict (`conflictingSeatIds`) → ตัดโต๊ะที่ชนใน <1ms แล้ว Cascade ยิงชุดถัดไปทันที
    - ถ้าโดน auth error (401/403) → หยุดทันทีไม่วน cascade เสียเวลา
    - ถ้าได้ holdId ซ้ำจากนัดอื่นใน burst เดียวกัน → auto-release ด้วย keepalive: true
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

    res = await page.evaluate("""async ({ candidates, dateIso, relDelays, alreadyOpen, reqTimeoutMs }) => {
        const tStart = performance.now();
        const holdUrl = "/api/trpc/table.holdSeats?batch=1";
        const releaseUrl = "/api/trpc/table.releaseSeats?batch=1";

        const releaseQuiet = (holdId) => {
            if (!holdId) return;
            try {
                fetch(releaseUrl, {
                    method: "POST",
                    headers: { "content-type": "application/json" },
                    body: JSON.stringify({ "0": { json: { holdId } } }),
                    keepalive: true,
                }).catch(() => {});
            } catch {}
        };

        const callHold = async (seatIds) => {
            const p0 = performance.now();
            const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
            const timer = ctrl ? setTimeout(() => ctrl.abort(), reqTimeoutMs) : null;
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
                    signal: ctrl ? ctrl.signal : undefined,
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
            } finally {
                if (timer) clearTimeout(timer);
            }
        };

        const isAuthError = (r) => r && (r.status === 401 || r.status === 403);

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
            if (!r) return false;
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
            let sawNotOpen = null;
            let authErr = null;
            let lastErr = null;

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
                            releaseQuiet(r.holdId);
                        }
                        return;
                    }
                    lastErr = r;
                    if (isAuthError(r)) {
                        authErr = r;
                        finish({ won: false, authErr: r, lastErr: r, waveIdx });
                        return;
                    }
                    if (isNotOpenError(r.message) && !sawNotOpen) {
                        sawNotOpen = r;
                    }
                    if (isConflictError(r) && !firstConflict) {
                        firstConflict = r;
                        finish({ won: false, conflict: r, sawNotOpen, lastErr: r, waveIdx });
                        return;
                    }
                    if (pending <= 0 && !done) {
                        finish({ won: false, conflict: firstConflict, sawNotOpen, authErr, lastErr, waveIdx });
                    }
                }, delay);
                timers.push(tid);
            });
        });

        let waveRes = await runWave(first, relDelays);

        if (waveRes.authErr) {
            return {
                ok: false,
                status: waveRes.authErr.status,
                message: waveRes.authErr.message || "Session หมดอายุ (401/403)",
                holdMs: Math.round(performance.now() - tStart),
                cascadeAttempts: 1,
                history,
            };
        }

        // ถ้า wave แรกมีนัดโดน "ยังไม่เปิด" (กรณี clock offset คลาดนิดหน่อย) → poll ถี่ 40ms ต่ออีกสูงสุด 1.5s
        if (!waveRes.won && !waveRes.conflict && !alreadyOpen && (waveRes.sawNotOpen || (waveRes.lastErr && isNotOpenError(waveRes.lastErr.message)))) {
            const notOpenMsg = (waveRes.sawNotOpen || waveRes.lastErr).message;
            history.push({ names: first.names, outcome: "early", msg: notOpenMsg });
            const pollDeadline = performance.now() + 1500;
            while (performance.now() < pollDeadline) {
                await new Promise(r => setTimeout(r, 40));
                const r = await callHold(first.seatIds);
                if (r.ok) {
                    waveRes = { won: true, hold: r, waveIdx: 99 };
                    break;
                }
                waveRes.lastErr = r;
                if (isAuthError(r)) {
                    return {
                        ok: false,
                        status: r.status,
                        message: r.message || "Session หมดอายุ (401/403)",
                        holdMs: Math.round(performance.now() - tStart),
                        cascadeAttempts: 1,
                        history,
                    };
                }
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

        const c0Err = waveRes.conflict || waveRes.lastErr || { message: "unknown error", conflicts: [] };
        // ถ้าไม่ใช่ conflict error (เช่น 500/network/timeout) ไม่ควร poison โต๊ะหรือวนยิงมั่ว
        if (!isConflictError(c0Err)) {
            history.push({ names: first.names, outcome: "error", msg: c0Err.message });
            return {
                ok: false,
                status: c0Err.status || 0,
                message: c0Err.message || "ไม่สามารถล็อกโต๊ะได้",
                holdMs: Math.round(performance.now() - tStart),
                cascadeAttempts: 1,
                history,
            };
        }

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
            if (isAuthError(r)) {
                history.push({ names: cand.names, outcome: "auth", msg: r.message });
                break;
            }
            if (!isConflictError(r)) {
                history.push({ names: cand.names, outcome: "error", msg: r.message });
                break;
            }
            history.push({ names: cand.names, outcome: "conflict", msg: r.message });
            if (r.conflicts && r.conflicts.length > 0) {
                for (const id of r.conflicts) conflicted.add(id);
            } else {
                for (const id of cand.seatIds) conflicted.add(id);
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
        "reqTimeoutMs": int(request_timeout_ms),
    })
    return res


def start_hold_heartbeat(
    page,
    hold_id: str,
    *,
    origin: str = "",
    logger=None,
    interval_secs: float = 4.5,
    max_consecutive_failures: int = 8,
) -> asyncio.Task:
    """Keep a PRAAO seat hold alive via periodic refreshSeatHold requests.

    Uses `page.context.request.post` when origin is known so page navigations
    or `about:blank` never kill the heartbeat, and tolerates transient errors
    up to `max_consecutive_failures`.
    """
    refresh_url = f"{origin.rstrip('/')}/api/trpc/table.refreshSeatHold?batch=1" if origin else ""

    async def _beat():
        consecutive_failures = 0
        while True:
            await asyncio.sleep(interval_secs)
            try:
                if page.is_closed():
                    return
                ctx = getattr(page, "context", None)
                api_req = getattr(ctx, "request", None) if ctx is not None else None
                if refresh_url and api_req is not None and hasattr(api_req, "post"):
                    await api_req.post(
                        refresh_url,
                        data={"0": {"json": {"holdId": hold_id}}},
                        timeout=4000,
                    )
                else:
                    cur_url = str(getattr(page, "url", "") or "")
                    if not cur_url.startswith(("http://", "https://")):
                        # Page still on about:blank; retry on next tick instead of dying
                        continue
                    await page.evaluate("""async (holdId) => {
                        const ctrl = new AbortController();
                        const t = setTimeout(() => ctrl.abort(), 3500);
                        try {
                            await fetch("/api/trpc/table.refreshSeatHold?batch=1", {
                                method: "POST",
                                headers: { "content-type": "application/json" },
                                body: JSON.stringify({ "0": { json: { holdId } } }),
                                signal: ctrl.signal,
                            });
                        } finally {
                            clearTimeout(t);
                        }
                    }""", hold_id)
                consecutive_failures = 0
            except asyncio.CancelledError:
                return
            except Exception as err:
                consecutive_failures += 1
                if logger:
                    logger.debug(
                        "  ⚠️ hold heartbeat error (%d/%d): %s",
                        consecutive_failures,
                        max_consecutive_failures,
                        err,
                    )
                if consecutive_failures >= max_consecutive_failures:
                    if logger:
                        logger.warning("  ⚠️ hold heartbeat หยุดทำงานหลังพลาดติดกัน %d ครั้ง", consecutive_failures)
                    return

    return asyncio.create_task(_beat())


async def stop_hold_heartbeat(task: Optional[asyncio.Task]) -> None:
    if task is None:
        return
    if not task.done():
        task.cancel()
    try:
        await asyncio.gather(task, return_exceptions=True)
    except Exception:
        pass


async def release_hold(page, hold_id: str, *, origin: str = "") -> None:
    if not hold_id:
        return
    release_url = f"{origin.rstrip('/')}/api/trpc/table.releaseSeats?batch=1" if origin else ""
    try:
        ctx = getattr(page, "context", None)
        api_req = getattr(ctx, "request", None) if ctx is not None else None
        if release_url and api_req is not None and hasattr(api_req, "post"):
            await api_req.post(
                release_url,
                data={"0": {"json": {"holdId": hold_id}}},
                timeout=3000,
            )
            return
    except Exception:
        pass
    try:
        if not page.is_closed():
            await page.evaluate("""async (holdId) => {
                await fetch("/api/trpc/table.releaseSeats?batch=1", {
                    method: "POST",
                    headers: { "content-type": "application/json" },
                    body: JSON.stringify({ "0": { json: { holdId } } }),
                    keepalive: true,
                });
            }""", hold_id)
    except Exception:
        pass
