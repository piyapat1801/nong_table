"""Payment window launcher route."""
from fastapi import APIRouter

from app.schemas import OpenPaymentRequest
from app.services.payment_manager import open_payment_window

router = APIRouter()


@router.post("/api/payments/open")
async def api_open_payment(body: OpenPaymentRequest):
    return await open_payment_window(
        body.shop, body.url, order_id=body.order_id, account_id=body.account_id
    )
