"""Orchestrator — countdown → prewarm → edge-sync + RTT lead + sub-ms spin → staggered shoot → retry"""
import asyncio
import contextlib
import ctypes
import inspect
import json
import os
import sys
import time
from datetime import datetime, date, timedelta
from pathlib import Path
from typing import Optional

from playwright.async_api import async_playwright

from . import telegram
from .power import keep_awake
from .profile import TZ_THAI
from .session import get_session_file
from .storage import path_lock, read_json_file, write_json_atomic
from .timesync import ClockSync, keepalive_ping, measure_clock

HISTORY_FILE = Path(__file__).resolve().parent.parent / "booking_history.json"


class SiblingWonError(Exception):
    """Raised when a sibling account in the same race batch already won and retries are stopped."""


def get_history_file() -> Path:
    override = os.environ.get("TABLEDECK_HISTORY_FILE", "").strip()
    if override:
        return Path(override)
    return HISTORY_FILE

_BLOCKED_RESOURCE_TYPES = {"image", "media", "font"}
_BLOCKED_HOST_SNIPPETS = (
    "google-analytics.com",
    "googletagmanager.com",
    "facebook.net",
    "doubleclick.net",
    "hotjar.com",
    "clarity.ms",
    "sentry.io",
)


@contextlib.contextmanager
def high_res_timer():
    """ตั้ง Windows timer resolution เป็น 1ms (จากเดิม 15.6ms) ระหว่างรอเวลายิง"""
    raised = False
    if sys.platform == "win32":
        try:
            ctypes.windll.winmm.timeBeginPeriod(1)
            raised = True
        except Exception:
            pass
    try:
        yield
    finally:
        if raised:
            try:
                ctypes.windll.winmm.timeEndPeriod(1)
            except Exception:
                pass


async def install_asset_blocker(page, *, enabled: bool = True):
    """บล็อกรูป/ฟอนต์/วิดีโอ/tracker เพื่อเร่งความเร็ว page.goto() & hydration"""
    if not enabled:
        return

    async def _route(route):
        try:
            req = route.request
            if req.resource_type in _BLOCKED_RESOURCE_TYPES:
                await route.abort()
                return
            url_l = req.url.lower()
            if any(s in url_l for s in _BLOCKED_HOST_SNIPPETS):
                await route.abort()
                return
            await route.continue_()
        except Exception:
            pass

    await page.route("**/*", _route)


async def wait_until_wall_ts(target_wall_ts: float) -> float:
    """รอจนถึง target_wall_ts (Unix epoch seconds) ด้วยความแม่นยำระดับ <1ms

    Returns: jitter_ms (เวลาจริง − เวลาเป้าหมาย; บวก = ช้ากว่าเป้า)
    """
    mono_target = time.perf_counter() + (target_wall_ts - time.time())
    while True:
        rem = mono_target - time.perf_counter()
        if rem <= 0:
            break
        if rem > 0.06:
            await asyncio.sleep(rem - 0.05)
        elif rem > 0.003:
            await asyncio.sleep(0.001)
        elif rem > 0.0006:
            # Cooperative yield so concurrent multi-account race tasks aren't starved
            await asyncio.sleep(0)
        else:
            # Final <0.6ms busy-spin for sub-millisecond fire precision
            while time.perf_counter() < mono_target:
                pass
            break
    return (time.perf_counter() - mono_target) * 1000.0


def _extract_plan_id(payload: dict):
    try:
        return payload["0"]["json"].get("tablePlan")
    except Exception:
        return None


def _extract_seats(payload: dict):
    try:
        return payload.get("_praao", {}).get("chosen_seats") or None
    except Exception:
        return None


def save_booking_history(
    result: dict,
    payload: dict,
    logger,
    *,
    shop: str = "",
    name: str,
    person: int,
    target_date: date,
    account_id: Optional[str] = None,
    account_label: Optional[str] = None,
    payment_url: Optional[str] = None,
    ms: Optional[float] = None,
    fire_jitter_ms: Optional[float] = None,
    clock: Optional[dict] = None,
    telemetry: Optional[dict] = None,
):
    hfile = get_history_file()
    entry = {
        "booked_at": datetime.now(TZ_THAI).isoformat(),
        "shop":      shop,
        "order_id":  result.get("id"),
        "url":       payment_url if payment_url is not None else result.get("url"),
        "name":      name, "person": person,
        "date":      target_date.strftime("%Y-%m-%d"),
        "tablePlan": _extract_plan_id(payload),
    }
    if account_id:
        entry["account_id"] = account_id
    if account_label:
        entry["account_label"] = account_label
    seats = _extract_seats(payload)
    if seats:
        entry["seats"] = seats
    if ms is not None:
        entry["ms"] = round(ms)
    if fire_jitter_ms is not None:
        entry["fire_jitter_ms"] = round(fire_jitter_ms, 2)
    if isinstance(clock, dict):
        entry["clock"] = {
            "offset": clock.get("offset"),
            "rtt_ms": clock.get("rtt_ms"),
            "uncertainty_ms": clock.get("uncertainty_ms"),
        }
    if isinstance(telemetry, dict):
        tel_subset = {
            k: telemetry[k]
            for k in ("hold_ms", "shoot_ms", "call_ms", "cascade_attempts")
            if telemetry.get(k) is not None
        }
        if tel_subset:
            entry["telemetry"] = tel_subset

    # Read-modify-write atomically under per-file lock (never silently wipe corrupt history)
    with path_lock(hfile):
        history = []
        if hfile.exists():
            raw_text = hfile.read_text(encoding="utf-8")
            parsed = json.loads(raw_text)
            if not isinstance(parsed, list):
                raise ValueError(f"{hfile.name} ผิดรูปแบบ (ต้องเป็น JSON list)")
            history = parsed
        history.append(entry)
        write_json_atomic(hfile, history)
    logger.info("  📁 บันทึก history → %s", hfile.name)


def _safe_stdout_write(text: str, *, end: str = "") -> None:
    try:
        print(text, end=end, flush=True)
    except (UnicodeEncodeError, OSError):
        try:
            safe = text.encode("ascii", errors="ignore").decode("ascii")
            print(safe, end=end, flush=True)
        except Exception:
            pass


async def _countdown(prewarm_at: datetime, logger):
    diff = (prewarm_at - datetime.now(TZ_THAI)).total_seconds()
    if diff > 0:
        d, rem = divmod(int(diff), 86400)
        h, m, s = rem // 3600, (rem % 3600) // 60, rem % 60
        span = f"{d} วัน {h} ชม. {m} นาที" if d else (f"{h} ชม. {m} นาที" if h else (f"{m} นาที {s} วินาที" if m else f"{s} วินาที"))
        logger.info(
            "⏰ รอเวลาเปิดจอง — เริ่ม pre-warm %s (อีก %s)",
            prewarm_at.strftime("%d/%m/%Y %H:%M:%S"),
            span,
        )
    while diff > 0:
        d, rem = divmod(int(diff), 86400)
        h, m, s = rem // 3600, (rem % 3600) // 60, rem % 60
        label = f"{d}d {h}h {m}m" if d else (f"{h}h {m}m {s}s" if h else (f"{m}m {s}s" if m else f"{s}s"))
        _safe_stdout_write(f"\r  ⏰ รออีก {label} จนถึง pre-warm...   ", end="")
        step = 60 if diff > 3600 else (10 if diff > 60 else 1)
        await asyncio.sleep(min(step, max(diff, 0.05)))
        diff = (prewarm_at - datetime.now(TZ_THAI)).total_seconds()
    _safe_stdout_write("", end="\n")


async def _call_prepare(driver, page, payload, target_date: date, *, already_open: bool, dry_run: bool):
    sig = inspect.signature(driver.prepare_form)
    kw = {}
    if "already_open" in sig.parameters:
        kw["already_open"] = already_open
    if "dry_run" in sig.parameters:
        kw["dry_run"] = dry_run
    return await driver.prepare_form(page, payload, target_date, **kw)


async def _call_shoot(driver, page, payload, pre_clicked: bool, *,
                      parallel: int, clock: Optional[ClockSync],
                      burst_offsets_ms: list, already_open: bool,
                      cancel_retries_event: Optional[asyncio.Event] = None):
    sig = inspect.signature(driver.shoot)
    kw = {"parallel": parallel}
    if "clock" in sig.parameters:
        kw["clock"] = clock
    if "burst_offsets_ms" in sig.parameters:
        kw["burst_offsets_ms"] = burst_offsets_ms
    if "already_open" in sig.parameters:
        kw["already_open"] = already_open
    if "cancel_retries_event" in sig.parameters:
        kw["cancel_retries_event"] = cancel_retries_event
    return await driver.shoot(page, payload, pre_clicked, **kw)


def _should_accept_resync(prev_clock: ClockSync, new_clock: ClockSync) -> bool:
    """Keep a valid T-90s edge-synced clock instead of overwriting with a degraded T-8s fallback."""
    if new_clock.edges > 0:
        return True
    if prev_clock.edges == 0 and new_clock.source != "none":
        return True
    return False


async def run(profile, driver, logger, *, name, person, phone,
              target_date: date, dry_run: bool = False, options: dict = None,
              on_event=None, account_id: str = "default",
              account_label: Optional[str] = None,
              cancel_retries_event: Optional[asyncio.Event] = None,
              on_win_signal=None,
              manage_keep_awake: bool = True,
              defer_telegram: bool = False):
    def emit(event: str, **data):
        if on_event:
            try:
                on_event(event, data)
            except Exception:
                pass

    setattr(driver, "account_id", account_id)

    fire_at      = profile.fire_at(target_date)
    now          = datetime.now(TZ_THAI)
    already_open = now >= fire_at
    prewarm_at   = fire_at - timedelta(seconds=profile.prewarm_secs)
    emit("init", fire_at=fire_at.isoformat(), prewarm_at=prewarm_at.isoformat(), already_open=already_open)

    bp_sig = inspect.signature(driver.build_payload)
    accepts_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in bp_sig.parameters.values())
    if options and accepts_kw:
        payload = driver.build_payload(name, person, phone, target_date, **options)
    else:
        payload = driver.build_payload(name, person, phone, target_date)

    keep_awake_ctx = keep_awake() if (manage_keep_awake and not dry_run) else contextlib.nullcontext()
    with keep_awake_ctx:
        # ── countdown (ข้ามถ้า dry-run หรือเปิดแล้ว) ───────────────────────────
        if not dry_run and not already_open:
            emit("phase", phase="countdown")
            await _countdown(prewarm_at, logger)

        if not dry_run and cancel_retries_event is not None and cancel_retries_event.is_set():
            raise SiblingWonError("บัญชีอื่นในกลุ่มจองสำเร็จแล้ว — ข้าม pre-warm อัตโนมัติ")

        emit("phase", phase="prewarming")
        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(
                    headless=True,
                    args=[
                        "--disable-blink-features=AutomationControlled",
                        "--disable-background-timer-throttling",
                        "--disable-renderer-backgrounding",
                        "--disable-backgrounding-occluded-windows",
                    ],
                )
                try:
                    sess = get_session_file(profile, account_id)
                    ctx = await browser.new_context(
                        storage_state=str(sess), **profile.ctx_opts()
                    )
                    page = await ctx.new_page()
                    await install_asset_blocker(page, enabled=profile.block_assets)

                    logger.info("\n  🔥 Pre-warm: โหลดหน้า + เตรียมข้อมูล (block_assets=%s)...", profile.block_assets)
                    pre_clicked = False
                    prewarm_tries = 1 if dry_run else 2
                    for pw_try in range(1, prewarm_tries + 1):
                        try:
                            pre_clicked = await _call_prepare(
                                driver, page, payload, target_date,
                                already_open=already_open, dry_run=dry_run,
                            )
                            break
                        except Exception as e:
                            if pw_try == prewarm_tries:
                                raise
                            logger.warning("  ⚠️  pre-warm รอบ %d พลาด (%s) — ลองใหม่...", pw_try, e)
                            await asyncio.sleep(0.8)

                    # ── server-time edge sync (ยิงผ่าน page HTTP/2 socket เดียวกัน!) ───
                    clock = await measure_clock(
                        ctx.request, profile.booking_url, page=page,
                        edges_target=2, fast=False, logger=logger,
                    )
                    emit("timesync", offset=clock.offset, clock=clock.to_dict())

                    if dry_run:
                        seats = _extract_seats(payload)
                        cascade_preview = payload.get("_praao", {}).get("cascade_preview") or []
                        logger.info("\n  🧪 DRY RUN — สรุปความพร้อม (ไม่จองจริง):")
                        logger.info("     tablePlan=%s date=%s name=%s person=%s",
                                    _extract_plan_id(payload),
                                    target_date.strftime("%Y-%m-%d"),
                                    name,
                                    person)
                        if seats:
                            logger.info("     seats=%s", ", ".join(seats))
                        if cascade_preview:
                            logger.info("     cascade top %d: %s",
                                        len(cascade_preview),
                                        " → ".join("+".join(c) for c in cascade_preview))
                        logger.info(
                            "     clock=%+.3fs (±%.0fms) · RTT=%.0fms · lead=%s(%.0fms) · burst=%s",
                            clock.offset, clock.uncertainty_ms, clock.rtt_ms,
                            "ON" if profile.rtt_lead else "OFF",
                            clock.lead_ms if profile.rtt_lead else 0.0,
                            profile.burst_offsets_ms,
                        )
                        logger.info("  ✅ DRY RUN ผ่าน — pipeline พร้อมยิงระดับปีศาจ")
                        res = {
                            "dry_run": True,
                            "tablePlan": _extract_plan_id(payload),
                            "seats": seats,
                            "cascade_preview": cascade_preview,
                            "offset": clock.offset,
                            "clock": clock.to_dict(),
                            "pre_clicked": pre_clicked,
                        }
                        emit("done", result=res)
                        return res

                    # ── waiting_fire: re-sync + keep-alive + sub-ms spin ──────────────
                    burst_offsets = profile.burst_offsets_ms
                    fire_jitter_ms = 0.0

                    if not already_open:
                        emit("phase", phase="waiting_fire")
                        with high_res_timer():
                            def compute_wake_ts(clk: ClockSync) -> float:
                                lead_s = (clk.lead_ms / 1000.0) if profile.rtt_lead else 0.0
                                first_burst_s = (min(burst_offsets) / 1000.0) if burst_offsets else 0.0
                                margin_s = profile.fire_margin_ms / 1000.0
                                return fire_at.timestamp() + margin_s - clk.offset - lead_s + first_burst_s

                            wake_ts = compute_wake_ts(clock)
                            resync_sec = max(4, profile.resync_before_secs)

                            # 1) รอจนถึง T − resync_sec แล้วซิงค์เวลาซ้ำอีกรอบ (กัน drift, มี timeout & fallback guard)
                            if wake_ts - time.time() > resync_sec + 2.5:
                                await wait_until_wall_ts(wake_ts - resync_sec)
                                logger.info("  🔄 Re-sync นาฬิกา + อุ่น TLS ก่อนยิง %ds...", resync_sec)
                                budget = max(0.8, min(2.4, (wake_ts - time.time()) - 2.2))
                                try:
                                    new_clock = await asyncio.wait_for(
                                        measure_clock(
                                            ctx.request, profile.booking_url, page=page,
                                            edges_target=1, fast=True, logger=logger,
                                        ),
                                        timeout=budget,
                                    )
                                    if _should_accept_resync(clock, new_clock):
                                        clock = new_clock
                                        emit("timesync", offset=clock.offset, clock=clock.to_dict())
                                        wake_ts = compute_wake_ts(clock)
                                    else:
                                        logger.warning(
                                            "  ⚠️  Re-sync ได้ค่าไม่แม่น (%s) — คงค่า clock เดิมจากช่วง pre-warm (%+.3fs)",
                                            new_clock.source, clock.offset,
                                        )
                                except Exception as rs_err:
                                    logger.warning("  ⚠️  Re-sync timeout/error (%s) — คงค่า clock เดิม", rs_err)

                            # 2) อุ่น HTTP/2 socket อีกครั้งที่ T − 2s (จำกัดเวลาไม่ให้เลย wake_ts)
                            if wake_ts - time.time() > 2.4:
                                await wait_until_wall_ts(wake_ts - 2.0)
                                ping_budget = max(0.3, min(1.4, (wake_ts - time.time()) - 0.35))
                                try:
                                    ping_ms = await asyncio.wait_for(
                                        keepalive_ping(page, profile.booking_url, timeout_ms=int(ping_budget * 1000)),
                                        timeout=ping_budget + 0.15,
                                    )
                                    if ping_ms is not None:
                                        logger.debug("  💓 keep-alive ping: %.1fms", ping_ms)
                                except Exception:
                                    pass

                            # 3) Spin-wait แม่นระดับ <1ms จนถึงจังหวะปล่อยกระสุนนัดแรก
                            fire_jitter_ms = await wait_until_wall_ts(wake_ts)
                            lead_used = clock.lead_ms if profile.rtt_lead else 0.0
                            logger.info(
                                "  🚀 ยิง! (offset %+.3fs ±%.0fms · RTT %.0fms · lead %.0fms · jitter %+.2fms · burst %s)",
                                clock.offset, clock.uncertainty_ms, clock.rtt_ms,
                                lead_used, fire_jitter_ms, burst_offsets,
                            )

                    # ── shoot + retry loop (ONLY network shoot + parse_result inside retry!) ──
                    if cancel_retries_event is not None and cancel_retries_event.is_set():
                        raise SiblingWonError("บัญชีอื่นในกลุ่มจองสำเร็จแล้ว — หยุดก่อนยิงอัตโนมัติ")

                    emit("phase", phase="shooting")
                    last_err = None
                    won_resp = None
                    won_result = None
                    won_ms = 0.0

                    for attempt in range(1, profile.max_retries + 1):
                        if cancel_retries_event is not None and cancel_retries_event.is_set():
                            raise SiblingWonError("บัญชีอื่นในกลุ่มจองสำเร็จแล้ว — หยุด retry อัตโนมัติ")

                        if attempt > 1:
                            logger.info("\n  🔄 retry (attempt %d/%d)...", attempt, profile.max_retries)
                            try:
                                pre_clicked = await _call_prepare(
                                    driver, page, payload, target_date,
                                    already_open=True, dry_run=False,
                                )
                            except Exception as e:
                                last_err = str(e)
                                logger.warning("  ⚠️  re-warm failed (attempt %d): %s", attempt, e)
                                if cancel_retries_event is not None and cancel_retries_event.is_set():
                                    raise SiblingWonError("บัญชีอื่นในกลุ่มจองสำเร็จแล้ว — หยุด retry อัตโนมัติ")
                                await asyncio.sleep(0.25)
                                continue
                            if cancel_retries_event is not None and cancel_retries_event.is_set():
                                raise SiblingWonError("บัญชีอื่นในกลุ่มจองสำเร็จแล้ว — หยุด retry อัตโนมัติ")
                        try:
                            t0 = time.perf_counter()
                            resp = await _call_shoot(
                                driver, page, payload, pre_clicked,
                                parallel=profile.parallel_shots,
                                clock=clock,
                                burst_offsets_ms=burst_offsets if (attempt == 1 and not already_open) else [0],
                                already_open=(already_open or attempt > 1),
                                cancel_retries_event=cancel_retries_event,
                            )
                            ms = (time.perf_counter() - t0) * 1000.0
                            parsed_result = driver.parse_result(resp)
                            won_resp = resp
                            won_result = parsed_result
                            won_ms = ms
                            break
                        except SiblingWonError:
                            raise
                        except Exception as e:
                            last_err = str(e)
                            logger.warning("  ❌ attempt %d: %s", attempt, e)
                            if cancel_retries_event is not None and cancel_retries_event.is_set():
                                raise SiblingWonError("บัญชีอื่นในกลุ่มจองสำเร็จแล้ว — หยุด retry อัตโนมัติ")

                    if won_result is None:
                        if cancel_retries_event is not None and cancel_retries_event.is_set():
                            raise SiblingWonError("บัญชีอื่นในกลุ่มจองสำเร็จแล้ว — หยุด retry อัตโนมัติ")
                        err_msg = f"จองไม่สำเร็จหลัง {profile.max_retries} ครั้ง" + (f" ({last_err})" if last_err else "")
                        logger.error("\n  ❌ %s", err_msg)
                        raise RuntimeError(err_msg)

                    # ── Post-win handling (OUTSIDE retry loop — never re-fires on local I/O error!) ──
                    oid = won_result.get("id", "?")
                    price = won_result.get("price")
                    url = won_result.get("url") or (
                        None if price == 0 else f"{profile.booking_url}/purchase/{oid}"
                    )
                    meta_telemetry = {}
                    if isinstance(won_resp, dict) and isinstance(won_resp.get("_telemetry"), dict):
                        meta_telemetry = won_resp["_telemetry"]

                    sibling_note = None
                    if on_win_signal:
                        try:
                            sibling_note = on_win_signal()
                        except Exception:
                            pass

                    logger.info(
                        "\n  ✅ จองสำเร็จ! (รวม %.0fms%s)",
                        won_ms,
                        f" · hold {meta_telemetry['hold_ms']}ms" if meta_telemetry.get("hold_ms") is not None else "",
                    )
                    logger.info("  Order ID  : %s", oid)
                    seats = _extract_seats(payload)
                    if seats:
                        logger.info("  โต๊ะที่ได้ : %s", ", ".join(seats))
                    logger.info("  ลิงก์ชำระ : %s", url or "(ฟรี ไม่ต้องชำระเงิน)")
                    logger.info("=" * 50)
                    clock_dict = clock.to_dict()

                    try:
                        save_booking_history(
                            won_result,
                            payload,
                            logger,
                            shop=profile.slug,
                            name=name,
                            person=person,
                            target_date=target_date,
                            account_id=account_id,
                            account_label=account_label,
                            payment_url=url,
                            ms=won_ms,
                            fire_jitter_ms=fire_jitter_ms,
                            clock=clock_dict,
                            telemetry=meta_telemetry,
                        )
                    except Exception as hist_err:
                        logger.warning("  ⚠️ บันทึก booking_history.json ไม่สำเร็จ (%s) — การจองสำเร็จแล้ว!", hist_err)

                    out = {
                        "order_id": oid,
                        "url": url,
                        "price": price,
                        "seats": seats,
                        "ms": round(won_ms),
                        "tablePlan": _extract_plan_id(payload),
                        "clock": clock_dict,
                        "fire_jitter_ms": round(fire_jitter_ms, 2),
                        "telemetry": meta_telemetry,
                        "account_id": account_id,
                        "account_label": account_label,
                        "sibling_note": sibling_note,
                    }
                    emit("done", result=out)

                    if not defer_telegram:
                        try:
                            await telegram.notify_booking_success(
                                shop_name=profile.name,
                                guest_name=name,
                                person=person,
                                target_date=target_date,
                                order_id=oid,
                                payment_url=url,
                                price=price,
                                seats=seats,
                                arrival_time=(options or {}).get("arrival_time"),
                                ms=won_ms,
                                account_label=account_label,
                                sibling_note=sibling_note,
                                logger=logger,
                            )
                        except Exception as tg_err:
                            logger.warning("  ⚠️ ส่ง Telegram แจ้งผลไม่สำเร็จ (%s)", tg_err)
                    return out
                finally:
                    await browser.close()
        except SiblingWonError:
            raise
        except Exception as run_err:
            if not dry_run and not defer_telegram:
                try:
                    await telegram.notify_booking_failed(
                        shop_name=profile.name,
                        guest_name=name,
                        person=person,
                        target_date=target_date,
                        error=str(run_err),
                        seats=_extract_seats(payload) or (options or {}).get("seat_override"),
                        arrival_time=(options or {}).get("arrival_time"),
                        account_label=account_label,
                        logger=logger,
                    )
                except Exception:
                    pass
            raise
