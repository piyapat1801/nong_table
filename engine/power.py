"""Windows Sleep Prevention (Keep-Awake) for overnight booking countdowns.

Uses SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED) on Windows
so the PC stays awake for scheduled snipes while still allowing the monitor
to turn off normally (does NOT set ES_DISPLAY_REQUIRED).
"""
from __future__ import annotations

import contextlib
import ctypes
import sys
import threading
from typing import Callable, Optional

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def _default_set_execution_state(flags: int) -> bool:
    if sys.platform != "win32":
        return False
    try:
        res = ctypes.windll.kernel32.SetThreadExecutionState(flags)
        return bool(res)
    except Exception:
        return False


class KeepAwakeManager:
    """Reference-counted Windows keep-awake controller."""

    def __init__(self, set_state_fn: Optional[Callable[[int], bool]] = None):
        self._set_state = set_state_fn or _default_set_execution_state
        self._lock = threading.Lock()
        self._ref_count = 0
        self._active = False

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active

    @property
    def ref_count(self) -> int:
        with self._lock:
            return self._ref_count

    def _apply_locked(self, want_active: bool) -> bool:
        if want_active == self._active:
            return self._active
        flags = (ES_CONTINUOUS | ES_SYSTEM_REQUIRED) if want_active else ES_CONTINUOUS
        self._set_state(flags)
        self._active = want_active
        return self._active

    def acquire(self) -> bool:
        with self._lock:
            self._ref_count += 1
            return self._apply_locked(True)

    def release(self) -> bool:
        with self._lock:
            self._ref_count = max(0, self._ref_count - 1)
            return self._apply_locked(self._ref_count > 0)

    def sync_active_jobs(self, active_job_count: int) -> bool:
        """Synchronize state directly with the server's active job count."""
        with self._lock:
            self._ref_count = max(0, int(active_job_count))
            return self._apply_locked(self._ref_count > 0)

    def reset(self) -> None:
        with self._lock:
            self._ref_count = 0
            self._apply_locked(False)


_GLOBAL_KEEP_AWAKE = KeepAwakeManager()


@contextlib.contextmanager
def keep_awake():
    """Context manager to keep Windows awake during CLI countdowns."""
    _GLOBAL_KEEP_AWAKE.acquire()
    try:
        yield
    finally:
        _GLOBAL_KEEP_AWAKE.release()
