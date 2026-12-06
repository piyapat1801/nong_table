"""Server-side booking presets stored atomically in presets.json."""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from .profile import TZ_THAI

ROOT_DIR = Path(__file__).resolve().parent.parent
MAX_PRESETS = 100


def get_presets_file() -> Path:
    override = os.environ.get("TABLEDECK_PRESETS_FILE", "").strip()
    if override:
        return Path(override)
    return ROOT_DIR / "presets.json"


def _read_all() -> List[Dict[str, Any]]:
    path = get_presets_file()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict) and x.get("id")]
    except Exception:
        pass
    return []


def _write_all(items: List[Dict[str, Any]]) -> None:
    path = get_presets_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(items[:MAX_PRESETS], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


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

    shop = str(data.get("shop") or "").strip()
    if not shop:
        raise ValueError("กรุณาระบุร้านค้า")

    raw_accounts = data.get("account_ids")
    account_ids: List[str] = []
    if isinstance(raw_accounts, list):
        for a in raw_accounts:
            s = str(a).strip()
            if s and s not in account_ids:
                account_ids.append(s)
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

    items = _read_all()
    items.insert(0, preset)
    _write_all(items)
    return preset


def delete_preset(preset_id: str) -> bool:
    items = _read_all()
    new_items = [x for x in items if x.get("id") != preset_id]
    if len(new_items) == len(items):
        return False
    _write_all(new_items)
    return True
