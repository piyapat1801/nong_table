"""Shop profile — โหลด config ต่อร้านจาก shops/<name>.json"""
import json
from dataclasses import dataclass, field
from datetime import datetime, date, timedelta, timezone
from pathlib import Path
from typing import List

from .storage import get_shops_dir, resolve_shop_file

SHOPS_DIR = Path(__file__).resolve().parent.parent / "shops"
TZ_THAI   = timezone(timedelta(hours=7))


@dataclass
class Profile:
    name: str
    driver: str
    booking_url: str
    trpc_url: str
    timing: dict
    viewport: dict
    user_agent: str
    selectors: dict
    payload: dict
    defaults: dict
    parallel_shots: int = 1
    max_retries: int = 3
    slug: str = "ratchhour"
    raw: dict = field(default_factory=dict)

    # ── derived helpers ──────────────────────────────────────────────────────
    @property
    def open_hour(self) -> int:
        return self.timing.get("open_hour", 12)

    @property
    def open_minute(self) -> int:
        return self.timing.get("open_minute", 0)

    @property
    def advance_days(self) -> int:
        return self.timing.get("advance_days", 7)

    @property
    def select_days(self) -> int:
        return self.timing.get("select_days", self.advance_days)

    @property
    def prewarm_secs(self) -> int:
        return self.timing.get("prewarm_secs", 90)

    @property
    def fire_margin_ms(self) -> int:
        return self.timing.get("fire_margin_ms", 0)

    @property
    def rtt_lead(self) -> bool:
        return bool(self.timing.get("rtt_lead", True))

    @property
    def resync_before_secs(self) -> int:
        return int(self.timing.get("resync_before_secs", 8))

    @property
    def block_assets(self) -> bool:
        return bool(self.timing.get("block_assets", True))

    @property
    def burst_offsets_ms(self) -> List[int]:
        raw = self.timing.get("burst_offsets_ms")
        if isinstance(raw, list) and raw:
            out = []
            for v in raw:
                try:
                    out.append(int(v))
                except (TypeError, ValueError):
                    pass
            if out:
                return sorted(out)
        if self.driver == "praao":
            return [-15, 10, 40, 80]
        return [0, 35, 90]

    def fire_at(self, target_date: date) -> datetime:
        """เวลาเปิดจอง = target − advance_days ที่ open_hour:open_minute (เวลาไทย)"""
        open_date = target_date - timedelta(days=self.advance_days)
        return datetime(open_date.year, open_date.month, open_date.day,
                        self.open_hour, self.open_minute, 0, tzinfo=TZ_THAI)

    def ctx_opts(self) -> dict:
        return {"viewport": self.viewport, "user_agent": self.user_agent}

    def sel(self, key: str) -> str:
        try:
            return self.selectors[key]
        except KeyError:
            raise KeyError(f"profile '{self.name}' ขาด selector '{key}'")


REQUIRED = ["name", "driver", "booking_url", "trpc_url", "timing",
            "viewport", "user_agent", "selectors", "payload", "defaults"]


def load_profile(name: str) -> Profile:
    shops_dir = get_shops_dir()
    path = resolve_shop_file(name, shops_dir)
    if not path.exists():
        available = ", ".join(sorted(p.stem for p in shops_dir.glob("*.json"))) or "(ไม่มี)"
        raise FileNotFoundError(f"❌ ไม่พบ shop profile '{name}' — มีให้เลือก: {available}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        raise ValueError(f"❌ อ่าน profile '{name}' ไม่สำเร็จ: {e}") from e
    if not isinstance(data, dict):
        raise ValueError(f"❌ profile '{name}' ต้องเป็น JSON object")
    missing = [k for k in REQUIRED if k not in data]
    if missing:
        raise ValueError(f"❌ profile '{name}' ขาด field: {', '.join(missing)}")
    return Profile(
        name=data["name"], driver=data["driver"],
        booking_url=data["booking_url"], trpc_url=data["trpc_url"],
        timing=data["timing"], viewport=data["viewport"],
        user_agent=data["user_agent"], selectors=data["selectors"],
        payload=data["payload"], defaults=data["defaults"],
        parallel_shots=data.get("parallel_shots", 1),
        max_retries=data.get("max_retries", 3),
        slug=path.stem,
        raw=data,
    )
