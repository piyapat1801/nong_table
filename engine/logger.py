"""Logging — console (สวยๆ) + ไฟล์ logs/book-YYYYMMDD.log (debug ย้อนหลัง)"""
import logging
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

LOGS_DIR = Path(__file__).resolve().parent.parent / "logs"
TZ_THAI  = timezone(timedelta(hours=7))


class _ConsoleFormatter(logging.Formatter):
    """console: โชว์แค่ข้อความ (ไอคอน emoji ทำหน้าที่ระดับอยู่แล้ว)"""
    def format(self, record):
        return record.getMessage()


def get_logger(shop: str = "ratchhour") -> logging.Logger:
    LOGS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(TZ_THAI).strftime("%Y%m%d")
    log_file = LOGS_DIR / f"book-{stamp}.log"

    logger = logging.getLogger(f"fastbook.{shop}")
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()
    logger.propagate = False

    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(_ConsoleFormatter())
    logger.addHandler(ch)

    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    ))
    logger.addHandler(fh)

    logger.debug("─" * 40)
    logger.debug("เริ่ม session ใหม่ (shop=%s)", shop)
    return logger
