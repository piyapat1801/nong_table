"""Server-side booking presets stored atomically in presets.json."""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from .accounts import normalize_account_id
from .profile import TZ_THAI
from .storage import read_json_file, validate_shop_slug, write_json_atomic

ROOT_DIR = Path(__file__).resolve().parent.parent
MAX_PRESETS = 100


def get_presets_file() -> Path:
    override = os.environ.get("TABLEDECK_PRESETS_FILE", "").strip()
    if override:
        return Path(override)
    return ROOT_DIR / "presets.json"


def _read_all(*, strict: bool = False) -> List[Dict[str, Any]]:
    path = get_presets_file()
    if not path.exists():
        return []
    data = read_json_file(path, default_factory=list, strict=strict)
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict) and x.get("id")]
    if strict:
        raise ValueError(f"ไฟล์ {path.name} ผิดรูปแบบ (ต้องเป็น JSON list)")
    return []


def _write_all(items: List[Dict[str, Any]]) -> None:
    write_json_atomic(get_presets_file(), items[:MAX_PRESETS])


def list_presets(shop: Optional[str] = None) -> List[Dict[str, Any]]:
    items = _read_all()
    if shop:
        items = [x for x in items if x.get("shop") == shop]
    return items


def create_preset(data: Dict[str, Any]) -> Dict[str, Any]:
    name = str(data.get("name") or "").strip()
    if not name:
        raise ValueError("กรุณาระบุชื่อ Preset")
    if len(name) > 50:
        raise ValueError("ชื่อ Preset ต้องไม่เกิน 50 ตัวอักษร")

    shop = validate_shop_slug(str(data.get("shop") or "").strip())

    raw_accounts = data.get("account_ids")
    account_ids: List[str] = []
    if isinstance(raw_accounts, list):
        for a in raw_accounts:
            s = str(a).strip()
            if not s:
                continue
            norm = normalize_account_id(s)
            if norm not in account_ids:
                account_ids.append(norm)
    if not account_ids:
        account_ids = ["default"]

    raw_seats = data.get("seat_override")
    seat_override: List[str] = []
    if isinstance(raw_seats, list):
        for s in raw_seats:
            st = str(s).strip().upper()
            if st and st not in seat_override:
                seat_override.append(st)

    person = max(1, min(30, int(data.get("person") or 4)))
    preset = {
        "id": f"pre_{uuid.uuid4().hex[:8]}",
        "name": name,
        "shop": shop,
        "account_ids": account_ids,
        "guest_name": str(data.get("guest_name") or "").strip(),
        "person": person,
        "phone": str(data.get("phone") or "").strip(),
        "arrival_time": str(data.get("arrival_time") or "").strip() or None,
        "seat_mode": "manual" if (data.get("seat_mode") == "manual" and seat_override) else "auto",
        "seat_override": seat_override,
        "strict_seats": bool(data.get("strict_seats", False)),
        "stop_siblings_on_win": bool(data.get("stop_siblings_on_win", True)),
        "auto_open_payment": bool(data.get("auto_open_payment", True)),
        "created_at": datetime.now(TZ_THAI).isoformat(),
    }

    items = _read_all(strict=True)
    items.insert(0, preset)
    _write_all(items)
    return preset


def delete_preset(preset_id: str) -> bool:
    items = _read_all(strict=True)
    new_items = [x for x in items if x.get("id") != preset_id]
    if len(new_items) == len(items):
        return False
    _write_all(new_items)
    return True
