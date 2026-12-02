from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from app.engine.calc import ProtectionMode
from app.gateway.base import Side

UnmatchedPolicy = Literal["close_unmatched", "retry_failed", "block_only"]
GroupMode = Literal["reverse_2", "multi", "copy", "custom"]


class Protection(BaseModel):
    mode: ProtectionMode
    value: Decimal = Field(gt=0)


class LegIn(BaseModel):
    account_id: int
    side: Side
    volume: Decimal = Field(gt=0)
    label: str | None = Field(default=None, max_length=3, pattern=r"^[A-Z][A-Z0-9]{0,2}$")
    tp: Protection | None = None
    sl: Protection | None = None


class ExecuteTradeIn(BaseModel):
    mode: GroupMode = "reverse_2"
    instrument: str = Field(default="XAUUSD", max_length=32)
    legs: list[LegIn] = Field(min_length=1, max_length=50)
    tp: Protection | None = None  # common target (per leg)
    sl: Protection | None = None  # common stop (per leg)
    combined_target: Decimal | None = Field(default=None, gt=0)
    combined_max_loss: Decimal | None = Field(default=None, gt=0)
    close_remaining_leg: bool = True
    unmatched_policy: UnmatchedPolicy | None = None
    max_spread_points: int | None = Field(default=None, gt=0)
    max_exec_delay_ms: int | None = Field(default=None, gt=0)
    recalc_protection_after_fill: bool = True
    confirm_live: bool = False
    template_id: int | None = None
    preview_token: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def _check(self):
        ids = [leg.account_id for leg in self.legs]
        if len(set(ids)) != len(ids):
            raise ValueError("Each account may appear only once in a trade group")
        if self.mode == "reverse_2":
            if len(self.legs) != 2 or self.legs[0].side == self.legs[1].side:
                raise ValueError("Two-account reverse mode needs exactly two legs with opposite directions")
        return self


class QuickTradeIn(BaseModel):
    """Maps to the two big dashboard buttons."""
    account_a: int
    account_b: int
    instrument: str = "XAUUSD"
    direction: Literal["A_BUY_B_SELL", "A_SELL_B_BUY"]
    lot: Decimal | None = Field(default=None, gt=0)
    lot_a: Decimal | None = Field(default=None, gt=0)
    lot_b: Decimal | None = Field(default=None, gt=0)
    apply_account_multiplier: bool = False
    tp: Protection | None = None
    sl: Protection | None = None
    tp_a: Protection | None = None
    sl_a: Protection | None = None
    tp_b: Protection | None = None
    sl_b: Protection | None = None
    combined_target: Decimal | None = Field(default=None, gt=0)
    combined_max_loss: Decimal | None = Field(default=None, gt=0)
    close_remaining_leg: bool = True
    unmatched_policy: UnmatchedPolicy | None = None
    max_spread_points: int | None = None
    max_exec_delay_ms: int | None = None
    confirm_live: bool = False
    preview_token: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def _check(self):
        if self.account_a == self.account_b:
            raise ValueError("Account A and Account B must be different accounts")
        if self.lot is None and (self.lot_a is None or self.lot_b is None):
            raise ValueError("Provide a common lot size or individual lot sizes for both accounts")
        return self


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class TotpIn(BaseModel):
    code: str = Field(min_length=6, max_length=8)


class ForgotIn(BaseModel):
    email: EmailStr


class ResetIn(BaseModel):
    token: str
    new_password: str


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str


class AccountIn(BaseModel):
    display_name: str = Field(max_length=128)
    login: int = Field(gt=0)
    password: str = Field(min_length=1, max_length=128)
    broker_name: str
    server: str
    currency: str = Field(default="USD", min_length=3, max_length=3)
    account_type: str = "standard"
    is_live: bool = False
    category: Literal["normal", "credit", "other"] = "normal"
    terminal_path: str | None = None
    connector: Literal["simulator", "mt5_worker"] = "simulator"
    worker_url: str | None = None
    worker_secret: str | None = None
    default_lot: Decimal = Decimal("0.01")
    lot_multiplier: Decimal = Decimal("1")
    max_lot: Decimal | None = None
    trading_enabled: bool = True
    group_id: int | None = None
    notes: str | None = None
    auto_connect: bool = False
    acknowledge_hedging: bool = False

    @field_validator("currency")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.upper()


class CheckWorkerIn(BaseModel):
    worker_url: str = Field(min_length=8, max_length=512)
    worker_secret: str | None = Field(default=None, min_length=24, max_length=256)


class AccountUpdate(BaseModel):
    display_name: str | None = None
    password: str | None = None
    broker_name: str | None = None
    server: str | None = None
    currency: str | None = None
    account_type: str | None = None
    category: Literal["normal", "credit", "other"] | None = None
    terminal_path: str | None = None
    worker_url: str | None = None
    worker_secret: str | None = None
    default_lot: Decimal | None = None
    lot_multiplier: Decimal | None = None
    max_lot: Decimal | None = None
    trading_enabled: bool | None = None
    hedging_terms_acknowledged: bool | None = None
    notes: str | None = None


class AccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    display_name: str
    login: int
    broker_name: str
    server: str
    currency: str
    account_type: str
    is_live: bool
    category: str
    terminal_path: str | None
    connector: str
    worker_url: str | None
    default_lot: Decimal
    lot_multiplier: Decimal
    max_lot: Decimal | None
    trading_enabled: bool
    hedging_terms_acknowledged: bool
    notes: str | None


class SymbolMappingIn(BaseModel):
    account_id: int
    instrument: str
    broker_symbol: str


class ModifyPositionIn(BaseModel):
    account_id: int
    ticket: int
    sl: Decimal | None = None
    tp: Decimal | None = None
    allow_external: bool = False


class ClosePositionIn(BaseModel):
    account_id: int
    ticket: int
    volume: Decimal | None = None
    allow_external: bool = False


class CloseSelectedIn(BaseModel):
    positions: list[ClosePositionIn]


class TrailingIn(BaseModel):
    account_id: int
    ticket: int
    distance_points: int = Field(gt=0)
    step_points: int = Field(default=10, gt=0)


class RiskSettingsIn(BaseModel):
    max_lot_per_account: Decimal | None = None
    max_combined_lot: Decimal | None = None
    max_net_exposure_lots: Decimal | None = None
    max_open_positions: int | None = None
    max_daily_trades: int | None = None
    max_spread_points: int | None = None
    max_slippage_points: int | None = None
    min_free_margin: Decimal | None = None
    min_margin_level_pct: Decimal | None = None
    max_execution_delay_ms: int | None = None
    max_daily_loss: Decimal | None = None
    daily_profit_target: Decimal | None = None
    hourly_max_loss: Decimal | None = None
    hourly_profit_target: Decimal | None = None
    max_floating_loss: Decimal | None = None
    min_equity: Decimal | None = None
    trading_session_start: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    trading_session_end: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    default_unmatched_policy: UnmatchedPolicy | None = None


class LiveModeIn(BaseModel):
    enable: bool
    password: str
    totp_code: str | None = None
    confirmation_phrase: str


class TemplateLegIn(BaseModel):
    account_id: int | None = None
    leg_label: str
    side: Side
    lot: Decimal
    tp: Protection | None = None
    sl: Protection | None = None
    priority: int = 0


class TemplateIn(BaseModel):
    name: str
    symbol: str = "XAUUSD"
    mode: GroupMode = "reverse_2"
    tp: Protection | None = None
    sl: Protection | None = None
    combined_target: Decimal | None = None
    combined_max_loss: Decimal | None = None
    max_spread_points: int | None = None
    max_exec_delay_ms: int | None = None
    close_remaining_leg: bool = True
    legs: list[TemplateLegIn]


class UserIn(BaseModel):
    email: EmailStr
    full_name: str = ""
    password: str
    role: Literal["super_admin", "admin", "trader", "viewer"]


class UserUpdate(BaseModel):
    full_name: str | None = None
    role: Literal["super_admin", "admin", "trader", "viewer"] | None = None
    is_active: bool | None = None
    timezone: str | None = None
    permissions: dict[str, bool] | None = None
