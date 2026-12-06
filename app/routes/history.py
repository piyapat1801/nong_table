"""Booking history routes."""
import json
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from app import state
from engine.booking import get_history_file
from engine.storage import path_lock, write_json_atomic

router = APIRouter()


@router.get("/api/history")
async def api_history():
    return {"items": state.read_history()}


@router.delete("/api/history/{index}")
async def api_delete_history(
    index: int,
    booked_at: Optional[str] = Query(default=None),
    order_id: Optional[str] = Query(default=None),
):
    hfile = get_history_file()
    if not hfile.exists():
        raise HTTPException(404, "ยังไม่มีประวัติการจอง")

    with path_lock(hfile):
        try:
            items = json.loads(hfile.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as err:
            raise HTTPException(500, f"อ่านไฟล์ประวัติการจองไม่สำเร็จ: {err}")
        if not isinstance(items, list):
            raise HTTPException(500, "ไฟล์ประวัติการจองผิดรูปแบบ")

        target_idx: Optional[int] = None
        if booked_at or order_id:
            for i, it in enumerate(items):
                if booked_at and it.get("booked_at") != booked_at:
                    continue
                if order_id and str(it.get("order_id") or "") != order_id:
                    continue
                target_idx = i
                break
            # Never fall back to positional `index` when explicit identifiers did not match
            if target_idx is None:
                raise HTTPException(404, "ไม่พบรายการประวัติที่ระบุ (อาจถูกลบไปแล้ว)")
        else:
            if not (0 <= index < len(items)):
                raise HTTPException(404, "ไม่พบรายการ")
            target_idx = index

        items.pop(target_idx)
        write_json_atomic(hfile, items, trailing_newline=False)

    out = state.read_history()
    state.broadcast("history_update", {"items": out})
    return {"items": out}
