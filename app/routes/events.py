"""SSE event stream and health endpoints."""
import asyncio
import json
from datetime import datetime

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from app import state
from engine.profile import TZ_THAI

router = APIRouter()


@router.get("/api/events")
async def events_stream(request: Request):
    q: asyncio.Queue = asyncio.Queue(maxsize=250)
    state.sse_subscribers.add(q)

    async def gen():
        try:
            yield f"event: hello\ndata: {json.dumps({'now': datetime.now(TZ_THAI).isoformat()})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield msg
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            state.sse_subscribers.discard(q)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/api/health")
async def health():
    return {
        "ok": True,
        "now": datetime.now(TZ_THAI).isoformat(),
        "shops": state.list_shop_slugs(),
        "keep_awake_active": state.keep_awake_mgr.active,
    }
