"""Logging — console (สวยๆ) + ไฟล์ logs/book-YYYYMMDD.log (debug ย้อนหลัง)"""
import atexit
import logging
import sys
import threading
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Dict, Optional

LOGS_DIR = Path(__file__).resolve().parent.parent / "logs"
TZ_THAI  = timezone(timedelta(hours=7))

_HANDLER_LOCK = threading.Lock()
_FILE_HANDLERS: Dict[str, logging.FileHandler] = {}


class _ConsoleFormatter(logging.Formatter):
    """console: โชว์แค่ข้อความ (ไอคอน emoji ทำหน้าที่ระดับอยู่แล้ว)"""
    def format(self, record):
        return record.getMessage()


def get_daily_file_handler(log_file: Optional[Path] = None) -> logging.FileHandler:
    """Return a shared FileHandler for today's log file without leaking descriptors."""
    LOGS_DIR.mkdir(exist_ok=True)
    if log_file is None:
        stamp = datetime.now(TZ_THAI).strftime("%Y%m%d")
        log_file = LOGS_DIR / f"book-{stamp}.log"
    key = str(log_file.resolve())
    with _HANDLER_LOCK:
        existing = _FILE_HANDLERS.get(key)
        if existing is not None:
            return existing
        # Close stale handlers from previous dates
        for old_key in list(_FILE_HANDLERS.keys()):
            old_h = _FILE_HANDLERS.pop(old_key)
            try:
                old_h.flush()
                old_h.close()
            except Exception:
                pass
        fh = logging.FileHandler(log_file, encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s",
            datefmt="%H:%M:%S",
        ))
        _FILE_HANDLERS[key] = fh
        return fh


def close_all_file_handlers() -> None:
    with _HANDLER_LOCK:
        for key in list(_FILE_HANDLERS.keys()):
            h = _FILE_HANDLERS.pop(key)
            try:
                h.flush()
                h.close()
            except Exception:
                pass


atexit.register(close_all_file_handlers)


def get_logger(shop: str = "ratchhour") -> logging.Logger:
    fh = get_daily_file_handler()

    logger = logging.getLogger(f"fastbook.{shop}")
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    # Detach old handlers without closing the currently-active shared FileHandler
    for h in list(logger.handlers):
        logger.removeHandler(h)
        if isinstance(h, logging.FileHandler) and h is not fh:
            try:
                h.close()
            except Exception:
                pass

    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(_ConsoleFormatter())
    logger.addHandler(ch)
    logger.addHandler(fh)

    logger.debug("─" * 40)
    logger.debug("เริ่ม session ใหม่ (shop=%s)", shop)
    return logger
