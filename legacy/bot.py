"""
LINE Bot for Ratch Hour table reservations.

Conversation flow:
1. User: /จอง (or any trigger)
2. Bot: Ask for name
3. Bot: Ask for number of people
4. Bot: Ask for date (show available dates)
5. Bot: Ask for phone number
6. Bot: Ask for note (optional)
7. Bot: Confirm details → Submit → Reply with result
"""

import asyncio
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, Request, HTTPException
from linebot.v3 import WebhookHandler
from linebot.v3.exceptions import InvalidSignatureError
from linebot.v3.messaging import (
    AsyncApiClient,
    AsyncMessagingApi,
    Configuration,
    ReplyMessageRequest,
    TextMessage,
    QuickReply,
    QuickReplyItem,
    MessageAction,
)
from linebot.v3.webhooks import MessageEvent, TextMessageContent

from booking import book_table, get_available_dates, BookingError

load_dotenv()

LINE_CHANNEL_ACCESS_TOKEN = os.environ["LINE_CHANNEL_ACCESS_TOKEN"]
LINE_CHANNEL_SECRET = os.environ["LINE_CHANNEL_SECRET"]

configuration = Configuration(access_token=LINE_CHANNEL_ACCESS_TOKEN)
handler = WebhookHandler(LINE_CHANNEL_SECRET)
app = FastAPI()

# ── Conversation state (in-memory, keyed by user_id) ──────────────────────────
# Each state: {"step": str, "data": {...}}
sessions: dict[str, dict] = {}

STEPS = ["name", "seats", "date", "phone", "note", "confirm"]


# ── FastAPI routes ─────────────────────────────────────────────────────────────

@app.post("/webhook")
async def webhook(request: Request):
    signature = request.headers.get("X-Line-Signature", "")
    body = await request.body()
    try:
        handler.handle(body.decode(), signature)
    except InvalidSignatureError:
        raise HTTPException(status_code=400, detail="Invalid signature")
    return "OK"


@app.get("/health")
async def health():
    return {"status": "ok"}


# ── LINE event handler ─────────────────────────────────────────────────────────

@handler.add(MessageEvent, message=TextMessageContent)
def handle_message(event: MessageEvent):
    asyncio.create_task(_handle(event))


async def _handle(event: MessageEvent):
    user_id = event.source.user_id
    text = event.message.text.strip()

    async with AsyncApiClient(configuration) as api_client:
        line_bot_api = AsyncMessagingApi(api_client)

        # ── Start booking ──────────────────────────────────────────────────────
        if text in ["/จอง", "จองโต๊ะ", "จอง", "book", "/book"]:
            sessions[user_id] = {"step": "name", "data": {}}
            await _reply(line_bot_api, event, "📋 ยินดีต้อนรับสู่ระบบจองโต๊ะ Ratch Hour!\n\nกรุณาใส่ ชื่อผู้จอง:")
            return

        # ── Cancel ────────────────────────────────────────────────────────────
        if text in ["/ยกเลิก", "ยกเลิก", "cancel", "/cancel"]:
            sessions.pop(user_id, None)
            await _reply(line_bot_api, event, "❌ ยกเลิกการจองแล้ว")
            return

        # ── No active session ──────────────────────────────────────────────────
        if user_id not in sessions:
            await _reply(
                line_bot_api, event,
                "สวัสดีค่ะ 👋\nพิมพ์ /จอง หรือ จองโต๊ะ เพื่อเริ่มต้นจองโต๊ะ Ratch Hour"
            )
            return

        state = sessions[user_id]
        step = state["step"]
        data = state["data"]

        # ── Collect name ───────────────────────────────────────────────────────
        if step == "name":
            if len(text) < 2:
                await _reply(line_bot_api, event, "กรุณาใส่ชื่อให้ถูกต้อง (อย่างน้อย 2 ตัวอักษร)")
                return
            data["name"] = text
            state["step"] = "seats"
            await _reply(line_bot_api, event, "👥 จำนวนคน? (ใส่ตัวเลข เช่น 2)")
            return

        # ── Collect seats ──────────────────────────────────────────────────────
        if step == "seats":
            if not text.isdigit() or int(text) < 1 or int(text) > 30:
                await _reply(line_bot_api, event, "กรุณาใส่จำนวนคนเป็นตัวเลข 1-30")
                return
            data["seats"] = int(text)
            state["step"] = "date"

            available = await get_available_dates()
            qr_items = [
                QuickReplyItem(action=MessageAction(label=_format_date_label(d), text=d))
                for d in available[:6]
            ]
            await _reply(
                line_bot_api, event,
                "📅 เลือกวันที่จอง (จองได้ล่วงหน้าสูงสุด 7 วัน เปิดจองเวลา 12:00):",
                quick_reply=QuickReply(items=qr_items),
            )
            return

        # ── Collect date ───────────────────────────────────────────────────────
        if step == "date":
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", text):
                await _reply(line_bot_api, event, "กรุณาเลือกวันที่ในรูปแบบ YYYY-MM-DD เช่น 2026-05-15")
                return
            try:
                selected = datetime.strptime(text, "%Y-%m-%d")
                if selected.date() <= datetime.now().date():
                    await _reply(line_bot_api, event, "กรุณาเลือกวันพรุ่งนี้หรือหลังจากนั้น")
                    return
            except ValueError:
                await _reply(line_bot_api, event, "วันที่ไม่ถูกต้อง กรุณาลองใหม่")
                return
            data["date"] = text
            state["step"] = "phone"
            await _reply(line_bot_api, event, "📞 เบอร์โทรศัพท์ติดต่อ (0XXXXXXXXX):")
            return

        # ── Collect phone ──────────────────────────────────────────────────────
        if step == "phone":
            clean = text.replace("-", "").replace(" ", "")
            if not re.match(r"^0\d{8,9}$", clean):
                await _reply(line_bot_api, event, "กรุณาใส่เบอร์โทรศัพท์ให้ถูกต้อง เช่น 0812345678")
                return
            data["phone"] = clean
            state["step"] = "note"
            await _reply(
                line_bot_api, event,
                "📝 รายละเอียดเพิ่มเติม/Note (พิมพ์ข้ามได้ หรือใส่ข้อความ):",
                quick_reply=QuickReply(items=[
                    QuickReplyItem(action=MessageAction(label="ไม่มี", text="ไม่ระบุ")),
                ]),
            )
            return

        # ── Collect note ───────────────────────────────────────────────────────
        if step == "note":
            data["note"] = "" if text in ["ไม่ระบุ", "ไม่มี", "-"] else text
            state["step"] = "confirm"

            summary = _format_summary(data)
            await _reply(
                line_bot_api, event,
                f"📋 สรุปการจอง:\n{summary}\n\nยืนยันการจองนี้?",
                quick_reply=QuickReply(items=[
                    QuickReplyItem(action=MessageAction(label="✅ ยืนยัน", text="ยืนยัน")),
                    QuickReplyItem(action=MessageAction(label="❌ ยกเลิก", text="ยกเลิก")),
                ]),
            )
            return

        # ── Confirm ────────────────────────────────────────────────────────────
        if step == "confirm":
            if text == "ยืนยัน":
                await _reply(line_bot_api, event, "⏳ กำลังจองโต๊ะ กรุณารอสักครู่...")
                sessions.pop(user_id, None)

                try:
                    result = await book_table(
                        name=data["name"],
                        seats=data["seats"],
                        date=data["date"],
                        phone=data["phone"],
                        note=data.get("note", ""),
                    )
                    if result["success"]:
                        msg = f"✅ {result['message']}"
                        if result.get("payment_url"):
                            msg += f"\n\n💳 ลิงก์ชำระเงิน:\n{result['payment_url']}"
                    else:
                        msg = f"❌ {result['message']}"
                except BookingError as e:
                    msg = f"❌ เกิดข้อผิดพลาด: {e}"

                await _reply(line_bot_api, event, msg)
            else:
                sessions.pop(user_id, None)
                await _reply(line_bot_api, event, "❌ ยกเลิกการจองแล้ว พิมพ์ /จอง เพื่อเริ่มใหม่")


# ── Helpers ────────────────────────────────────────────────────────────────────

async def _reply(api: AsyncMessagingApi, event, text: str, quick_reply=None):
    msg = TextMessage(text=text, quick_reply=quick_reply)
    await api.reply_message(
        ReplyMessageRequest(reply_token=event.reply_token, messages=[msg])
    )


def _format_date_label(date_str: str) -> str:
    """Convert 2026-05-15 → 15 พ.ค."""
    d = datetime.strptime(date_str, "%Y-%m-%d")
    months = ["", "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
               "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
    day_names = ["จ", "อ", "พ", "พฤ", "ศ", "ส", "อา"]
    return f"{day_names[d.weekday()]} {d.day} {months[d.month]}"


def _format_summary(data: dict) -> str:
    d = datetime.strptime(data["date"], "%Y-%m-%d")
    months = ["", "มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน",
               "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม"]
    day_names = ["จันทร์", "อังคาร", "พุธ", "พฤหัส", "ศุกร์", "เสาร์", "อาทิตย์"]
    date_str = f"{day_names[d.weekday()]}ที่ {d.day} {months[d.month]} {d.year + 543}"

    lines = [
        f"👤 ชื่อ: {data['name']}",
        f"👥 จำนวนคน: {data['seats']} คน",
        f"📅 วันที่: {date_str}",
        f"📞 เบอร์: {data['phone']}",
    ]
    if data.get("note"):
        lines.append(f"📝 Note: {data['note']}")
    lines.append("⏰ เวลา: รับโต๊ะไม่เกิน 20:30 (500 บาท)")
    return "\n".join(lines)


if __name__ == "__main__":
    port = int(os.getenv("PORT", 8000))
    uvicorn.run("bot:app", host="0.0.0.0", port=port, reload=False)
