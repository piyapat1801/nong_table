"""Pydantic request schemas for TableDeck REST API."""
from typing import List, Optional

from pydantic import BaseModel, Field


class ShopConfigPatch(BaseModel):
    phone: Optional[str] = None
    prewarm_secs: Optional[int] = Field(default=None, ge=10, le=600)
    fire_margin_ms: Optional[int] = Field(default=None, ge=-200, le=5000)
    parallel_shots: Optional[int] = Field(default=None, ge=1, le=5)
    max_retries: Optional[int] = Field(default=None, ge=1, le=10)
    rtt_lead: Optional[bool] = None
    block_assets: Optional[bool] = None
    resync_before_secs: Optional[int] = Field(default=None, ge=4, le=60)
    burst_offsets_ms: Optional[List[int]] = None


class CreateJobRequest(BaseModel):
    shop: str
    account_id: Optional[str] = None
    name: str = ""
    person: int = Field(default=4, ge=1, le=30)
    phone: Optional[str] = None
    target_date: str
    dry_run: bool = False
    arrival_time: Optional[str] = None
    seat_override: Optional[List[str]] = None
    strict_seats: bool = False
    auto_open_payment: bool = True
    stop_siblings_on_win: bool = True


class CreateBatchJobRequest(BaseModel):
    shop: str
    account_ids: List[str]
    name: str = ""
    person: int = Field(default=4, ge=1, le=30)
    phone: Optional[str] = None
    target_date: str
    dry_run: bool = False
    arrival_time: Optional[str] = None
    seat_override: Optional[List[str]] = None
    strict_seats: bool = False
    auto_open_payment: bool = True
    stop_siblings_on_win: bool = True


class EditJobRequest(BaseModel):
    account_id: Optional[str] = None
    name: Optional[str] = None
    person: Optional[int] = Field(default=None, ge=1, le=30)
    phone: Optional[str] = None
    target_date: Optional[str] = None
    arrival_time: Optional[str] = None
    seat_override: Optional[List[str]] = None
    strict_seats: Optional[bool] = None
    auto_open_payment: Optional[bool] = None


class CreateAccountRequest(BaseModel):
    label: str
    default_phone: str = ""


class UpdateAccountRequest(BaseModel):
    label: Optional[str] = None
    default_phone: Optional[str] = None


class CreatePresetRequest(BaseModel):
    name: str
    shop: str
    account_ids: List[str] = Field(default_factory=lambda: ["default"])
    guest_name: str = ""
    person: int = Field(default=4, ge=1, le=30)
    phone: str = ""
    arrival_time: Optional[str] = None
    seat_mode: str = "auto"
    seat_override: List[str] = Field(default_factory=list)
    strict_seats: bool = False
    stop_siblings_on_win: bool = True
    auto_open_payment: bool = True


class OpenPaymentRequest(BaseModel):
    shop: str
    url: str
    order_id: Optional[str] = None
    account_id: Optional[str] = None


class TelegramConfigPatch(BaseModel):
    bot_token: Optional[str] = None
    chat_id: Optional[str] = None
    enabled: Optional[bool] = None
