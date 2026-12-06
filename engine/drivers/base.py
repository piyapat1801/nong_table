"""Driver ABC — สัญญาที่ flow ของแต่ละร้านต้อง implement

แยก *พฤติกรรม* (กรอก form / เลือกวัน / แก้ CAPTCHA / ยิง) ออกจาก engine กลาง
ร้านใหม่ที่ flow ต่าง = เขียน driver ใหม่ subclass จากตัวนี้ แล้ว register
"""
from abc import ABC, abstractmethod
from datetime import date


class BookingDriver(ABC):
    def __init__(self, profile, logger, *, account_id: str = "default"):
        self.p = profile
        self.log = logger
        self.account_id = account_id

    @abstractmethod
    def build_payload(self, name: str, person: int, phone: str,
                      target_date: date, note=None) -> dict:
        """สร้าง payload สำหรับ createTableOrder (รูปแบบเฉพาะร้าน)"""

    @abstractmethod
    async def prepare_form(self, page, payload: dict, target_date: date) -> bool:
        """โหลดหน้า + เลือกวัน + detect plan + กรอก form + pre-click CAPTCHA
        Returns: pre_clicked (bool) — True ถ้า CAPTCHA section พร้อมแล้ว
        """

    @abstractmethod
    async def shoot(self, page, payload: dict, pre_clicked: bool,
                   parallel: int = 1) -> dict:
        """ยิง createTableOrder (ยิงขนานได้) — คืน raw response (list/dict)"""

    @abstractmethod
    def parse_result(self, resp) -> dict:
        """แกะ response → dict ผลลัพธ์ หรือ raise RuntimeError(ข้อความ error)"""
