"""Proactive Pre-Fire Session Watchdog.

Periodically checks sessions for scheduled countdown jobs at T-30m and T-10m
before `fire_at` so expired LINE sessions are caught early and alerted via
Telegram + SSE UI warning — WITHOUT cancelling the scheduled job.
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional, Tuple

from . import accounts as account_store
from . import telegram as telegram_notify
from .profile import TZ_THAI, load_profile
from .session import check_session_detailed

DEFAULT_CHECKPOINTS_SECS: Tuple[Tuple[str, int], ...] = (
    ("T-30m", 30 * 60),
    ("T-10m", 10 * 60),
)
CACHE_REUSE_SECS = 5 * 60  # Dedupe repeated checks on same (shop, account) within 5 minutes
ALERT_RETENTION_SECS = 24 * 3600


class SessionWatchdog:
    def __init__(
        self,
        *,
        get_jobs_fn: Callable[[], Iterable[Dict[str, Any]]],
        on_session_checked: Callable[[str, str, bool, str], None],
        on_job_warning: Callable[[Dict[str, Any], Optional[str], str, str], None],
        check_session_fn: Optional[Callable[[Any, str], Awaitable[Optional[bool]]]] = None,
        notify_expired_fn: Optional[Callable[..., Awaitable[Dict[str, Any]]]] = None,
        load_profile_fn: Optional[Callable[[str], Any]] = None,
        now_fn: Optional[Callable[[], datetime]] = None,
        monotonic_fn: Optional[Callable[[], float]] = None,
        interval_secs: float = 30.0,
        checkpoints: Tuple[Tuple[str, int], ...] = DEFAULT_CHECKPOINTS_SECS,
    ):
        self._get_jobs = get_jobs_fn
        self._on_session_checked = on_session_checked
        self._on_job_warning = on_job_warning
        self._check_session = check_session_fn or self._default_check_session
        self._notify_expired = notify_expired_fn or telegram_notify.notify_session_expired
        self._load_profile = load_profile_fn or load_profile
        self._now = now_fn or (lambda: datetime.now(TZ_THAI))
        self._mono = monotonic_fn or time.monotonic
        self._interval_secs = max(1.0, float(interval_secs))
        self._checkpoints = tuple(sorted(checkpoints, key=lambda x: x[1], reverse=True))

        self._task: Optional[asyncio.Task] = None
        self._stopped = False
        # (job_id, slug, account_id, fire_at_iso, checkpoint_label) -> mono_ts once processed
        self._checked_job_points: Dict[Tuple[str, str, str, str, str], float] = {}
        # (slug, account_id) -> (mono_ts, valid_bool)
        self._recent_checks: Dict[Tuple[str, str], Tuple[float, bool]] = {}
        # (slug, account_id, fire_at_iso, checkpoint_label) -> mono_ts once Telegram alert succeeded
        self._alerted_points: Dict[Tuple[str, str, str, str], float] = {}

    @staticmethod
    async def _default_check_session(profile: Any, account_id: str) -> Optional[bool]:
        return await check_session_detailed(profile, account_id=account_id)

    def invalidate_cache(self, slug: str, account_id: Optional[str] = None) -> None:
        """Clear cached check result when a user manually re-checks or logs in."""
        try:
            acc = account_store.normalize_account_id(account_id)
        except ValueError:
            return
        self._recent_checks.pop((slug, acc), None)

    def clear_job(self, job_id: str) -> None:
        """Reset recorded checkpoints for an edited or removed job."""
        for key in list(self._checked_job_points.keys()):
            if key[0] == job_id:
                self._checked_job_points.pop(key, None)

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stopped = False
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._stopped = True
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except BaseException:
                pass
        self._task = None

    async def _loop(self) -> None:
        try:
            while not self._stopped:
                try:
                    await self.tick()
                except asyncio.CancelledError:
                    raise
                except BaseException:
                    pass
                await asyncio.sleep(self._interval_secs)
        except asyncio.CancelledError:
            return

    def _select_due_checkpoint(
        self,
        job_id: str,
        slug: str,
        acc_id: str,
        fire_at_iso: str,
        rem_secs: float,
        min_lead_secs: float,
    ) -> Optional[Tuple[str, int, List[str]]]:
        """Pick the most urgent due checkpoint not yet executed for this job version."""
        if rem_secs <= min_lead_secs:
            return None
        due: List[Tuple[str, int]] = []
        for label, secs in self._checkpoints:
            ckey = (job_id, slug, acc_id, fire_at_iso, label)
            if rem_secs <= secs and ckey not in self._checked_job_points:
                due.append((label, secs))
        if not due:
            return None
        chosen_label, chosen_secs = due[-1]
        wider_labels = [lbl for lbl, _ in due[:-1]]
        return chosen_label, chosen_secs, wider_labels

    def _prune_caches(self, active_ids: set, mono_now: float) -> None:
        for key in list(self._checked_job_points.keys()):
            if key[0] not in active_ids:
                self._checked_job_points.pop(key, None)
        for pair, (ts, _) in list(self._recent_checks.items()):
            if (mono_now - ts) >= CACHE_REUSE_SECS:
                self._recent_checks.pop(pair, None)
        for akey, ts in list(self._alerted_points.items()):
            if (mono_now - ts) >= ALERT_RETENTION_SECS:
                self._alerted_points.pop(akey, None)

    async def tick(self) -> List[Dict[str, Any]]:
        """Run one watchdog sweep. Returns list of check results (handy for tests)."""
        results: List[Dict[str, Any]] = []

        active_jobs = [
            j for j in list(self._get_jobs())
            if not j.get("dry_run") and j.get("status") in ("queued", "countdown")
        ]
        active_ids = {j["id"] for j in active_jobs}
        self._prune_caches(active_ids, self._mono())

        for job in active_jobs:
            # Re-verify status and clocks per iteration (previous _check_session may have taken 5-15s)
            if job.get("status") not in ("queued", "countdown"):
                continue

            now = self._now()
            mono_now = self._mono()
            job_id = job["id"]
            fire_at_iso = job.get("fire_at") or ""
            if not fire_at_iso:
                continue
            try:
                fire_at = datetime.fromisoformat(fire_at_iso)
                if fire_at.tzinfo is None:
                    fire_at = fire_at.replace(tzinfo=TZ_THAI)
            except Exception:
                continue

            slug = job.get("shop") or ""
            try:
                acc_id = account_store.normalize_account_id(job.get("account_id"))
            except ValueError:
                continue
            acc_label = job.get("account_label") or acc_id

            try:
                profile = self._load_profile(slug)
            except (Exception, SystemExit):
                continue

            rem_secs = (fire_at - now).total_seconds()
            min_lead = float(getattr(profile, "prewarm_secs", 90)) + 30.0
            picked = self._select_due_checkpoint(job_id, slug, acc_id, fire_at_iso, rem_secs, min_lead)
            if picked is None:
                continue

            cp_label, _cp_secs, wider_labels = picked
            pair = (slug, acc_id)

            recent = self._recent_checks.get(pair)
            if recent and (mono_now - recent[0]) < CACHE_REUSE_SECS:
                valid: Optional[bool] = recent[1]
                reused = True
            else:
                try:
                    raw_valid = await self._check_session(profile, acc_id)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    # Transient error — do not mark checkpoint done or alert falsely
                    continue
                if raw_valid is None:
                    # Indeterminate transient network failure — retry on next sweep
                    continue
                valid = bool(raw_valid)
                mono_after = self._mono()
                self._recent_checks[pair] = (mono_after, valid)
                reused = False
                try:
                    self._on_session_checked(slug, acc_id, valid, self._now().isoformat())
                except Exception:
                    pass

            # Re-verify job is still eligible after async session check
            if job.get("status") not in ("queued", "countdown"):
                continue

            # Mark checkpoint (and any wider skipped ones) only AFTER check succeeded
            mark_ts = self._mono()
            self._checked_job_points[(job_id, slug, acc_id, fire_at_iso, cp_label)] = mark_ts
            for wl in wider_labels:
                self._checked_job_points[(job_id, slug, acc_id, fire_at_iso, wl)] = mark_ts

            rem_after = (fire_at - self._now()).total_seconds()
            mins_left = max(1, int(round(rem_after / 60.0)))
            if valid:
                self._on_job_warning(
                    job,
                    None,
                    f"✅ Watchdog ({cp_label}): Session บัญชี {acc_label} พร้อมใช้งาน (อีก ~{mins_left} นาทีเปิดจอง)",
                    "INFO",
                )
            else:
                warn_msg = (
                    f"Session บัญชี {acc_label} หมดอายุ (ตรวจพบก่อนเปิดจอง ~{mins_left} นาที) "
                    f"— กด Login LINE ใหม่ใน TableDeck ได้เลย คิวจะทำงานต่ออัตโนมัติ"
                )
                self._on_job_warning(job, warn_msg, f"⚠️ Watchdog ({cp_label}): {warn_msg}", "WARNING")
                alert_key = (slug, acc_id, fire_at_iso, cp_label)
                if alert_key not in self._alerted_points:
                    try:
                        tg_res = await self._notify_expired(
                            shop_name=profile.name,
                            account_label=acc_label,
                            target_date=job.get("target_date"),
                            fire_at_str=fire_at.strftime("%d/%m/%Y %H:%M"),
                            minutes_left=mins_left,
                            checkpoint=cp_label,
                        )
                        if not isinstance(tg_res, dict) or tg_res.get("ok") or tg_res.get("skipped"):
                            self._alerted_points[alert_key] = self._mono()
                    except Exception:
                        pass

            results.append({
                "job_id": job_id,
                "shop": slug,
                "account_id": acc_id,
                "checkpoint": cp_label,
                "valid": valid,
                "reused": reused,
            })

        return results
