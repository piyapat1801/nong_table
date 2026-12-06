"""Telegram notification config & test routes."""
import asyncio

from fastapi import APIRouter, HTTPException

from app.schemas import TelegramConfigPatch
from engine import telegram as telegram_notify

router = APIRouter()


@router.get("/api/telegram")
async def api_telegram_status():
    return await asyncio.to_thread(telegram_notify.get_status, fetch_bot=True)


@router.post("/api/telegram/config")
async def api_telegram_config(body: TelegramConfigPatch):
    try:
        return await asyncio.to_thread(
            telegram_notify.save_config,
            bot_token=body.bot_token,
            chat_id=body.chat_id,
            enabled=body.enabled,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/telegram/detect")
async def api_telegram_detect():
    res = await asyncio.to_thread(telegram_notify.detect_chat_id, save=True)
    if not res.get("ok"):
        raise HTTPException(400, res.get("message") or "ตรวจจับ Chat ID ไม่สำเร็จ")
    return res


@router.post("/api/telegram/test")
async def api_telegram_test():
    res = await telegram_notify.notify_test()
    if not res.get("ok"):
        raise HTTPException(400, res.get("description") or "ส่งข้อความทดสอบไม่สำเร็จ")
    return {"ok": True, "status": telegram_notify.get_status(fetch_bot=False)}
