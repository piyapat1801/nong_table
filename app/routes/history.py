"""Booking history routes."""
import json
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from app import state
from engine.booking import get_history_file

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
    items = json.loads(hfile.read_text(encoding="utf-8"))
    target_idx: Optional[int] = None
    if booked_at or order_id:
        for i, it in enumerate(items):
            if booked_at and it.get("booked_at") != booked_at:
                continue
            if order_id and str(it.get("order_id") or "") != order_id:
                continue
            target_idx = i
            break
    if target_idx is None:
        if not (0 <= index < len(items)):
            raise HTTPException(404, "ไม่พบรายการ")
        target_idx = index
    items.pop(target_idx)
    tmp = hfile.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(hfile)
    out = state.read_history()
    state.broadcast("history_update", {"items": out})
    return {"items": out}
