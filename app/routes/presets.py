"""Server-side booking preset CRUD routes."""
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from app import state
from app.schemas import CreatePresetRequest
from engine import presets as preset_store

router = APIRouter()


@router.get("/api/presets")
async def api_list_presets(shop: Optional[str] = Query(default=None)):
    return {"presets": preset_store.list_presets(shop=shop)}


@router.post("/api/presets")
async def api_create_preset(body: CreatePresetRequest):
    safe_slug = state.require_shop_exists(body.shop)
    try:
        payload = body.model_dump()
        payload["shop"] = safe_slug
        preset = preset_store.create_preset(payload)
    except ValueError as e:
        raise HTTPException(400, str(e))
    state.broadcast("presets_update", {"presets": preset_store.list_presets()})
    return preset


@router.delete("/api/presets/{preset_id}")
async def api_delete_preset(preset_id: str):
    ok = preset_store.delete_preset(preset_id)
    if not ok:
        raise HTTPException(404, "ไม่พบ Preset นี้")
    state.broadcast("presets_update", {"presets": preset_store.list_presets()})
    return {"deleted": True}
