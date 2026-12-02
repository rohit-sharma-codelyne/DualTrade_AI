"""PostgreSQL schema (SQLAlchemy 2.0). Financial values use NUMERIC; timestamps are UTC."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

class ExactDecimal(TypeDecorator):
    """NUMERIC on PostgreSQL; on SQLite (tests/dev only) stored as text so Decimals stay exact."""

    impl = Numeric
    cache_ok = True

    def __init__(self, precision: int, scale: int):
        super().__init__(precision, scale, asdecimal=True)
        self.precision, self.scale = precision, scale

    def load_dialect_impl(self, dialect):
        if dialect.name == "sqlite":
            return dialect.type_descriptor(String(64))
        return dialect.type_descriptor(Numeric(self.precision, self.scale, asdecimal=True))

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return str(Decimal(str(value))) if dialect.name == "sqlite" else Decimal(str(value))

    def process_result_value(self, value, dialect):
        return None if value is None else Decimal(str(value))


MONEY = ExactDecimal(20, 8)
PRICE = ExactDecimal(24, 10)
VOLUME = ExactDecimal(14, 4)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def TS(nullable: bool = True):  # noqa: N802
    return mapped_column(DateTime(timezone=True), nullable=nullable)


# --------------------------------------------------------------------------- users & auth
class Role(Base):
    __tablename__ = "roles"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(32), unique=True)
    description: Mapped[str | None] = mapped_column(String(255))


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(128), default="")
    password_hash: Mapped[str] = mapped_column(String(255))
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    totp_secret_enc: Mapped[str | None] = mapped_column(Text)
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata")
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = TS()
    last_login_at: Mapped[datetime | None] = TS()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    role: Mapped[Role] = relationship(lazy="joined")


class UserPermission(Base):
    __tablename__ = "user_permissions"
    __table_args__ = (UniqueConstraint("user_id", "permission"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    permission: Mapped[str] = mapped_column(String(64))
    granted: Mapped[bool] = mapped_column(Boolean, default=True)


class UserSession(Base):
    __tablename__ = "user_sessions"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(512))
    mfa_passed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    revoked_at: Mapped[datetime | None] = TS()


class LoginHistory(Base):
    __tablename__ = "login_history"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    email: Mapped[str] = mapped_column(String(255))
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(512))
    success: Mapped[bool] = mapped_column(Boolean)
    reason: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class PasswordResetToken(Base):
    __tablename__ = "password_reset_tokens"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(128), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = TS()


# --------------------------------------------------------------------------- accounts
class MT5Account(Base):
    __tablename__ = "mt5_accounts"
    __table_args__ = (UniqueConstraint("login", "server", name="uq_account_login_server"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    display_name: Mapped[str] = mapped_column(String(128))
    login: Mapped[int] = mapped_column(BigInteger)
    password_enc: Mapped[str] = mapped_column(Text)  # AES-256-GCM, never returned by APIs
    broker_name: Mapped[str] = mapped_column(String(128))
    server: Mapped[str] = mapped_column(String(128))
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    account_type: Mapped[str] = mapped_column(String(32), default="standard")
    is_live: Mapped[bool] = mapped_column(Boolean, default=False)
    category: Mapped[str] = mapped_column(String(16), default="normal")  # normal | credit | other
    terminal_path: Mapped[str | None] = mapped_column(String(512))
    connector: Mapped[str] = mapped_column(String(16), default="simulator")  # simulator | mt5_worker
    worker_url: Mapped[str | None] = mapped_column(String(512))
    worker_secret_enc: Mapped[str | None] = mapped_column(Text)
    default_lot: Mapped[Decimal] = mapped_column(VOLUME, default=Decimal("0.01"))
    lot_multiplier: Mapped[Decimal] = mapped_column(VOLUME, default=Decimal("1"))
    max_lot: Mapped[Decimal | None] = mapped_column(VOLUME)
    trading_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    hedging_terms_acknowledged: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    removed_at: Mapped[datetime | None] = TS()


class AccountGroup(Base):
    __tablename__ = "account_groups"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    description: Mapped[str | None] = mapped_column(Text)


class AccountGroupMember(Base):
    __tablename__ = "account_group_members"
    __table_args__ = (UniqueConstraint("group_id", "account_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("account_groups.id", ondelete="CASCADE"))
    account_id: Mapped[int] = mapped_column(ForeignKey("mt5_accounts.id", ondelete="CASCADE"))
    leg_label: Mapped[str] = mapped_column(String(8), default="A")


class SymbolMapping(Base):
    __tablename__ = "symbol_mappings"
    __table_args__ = (UniqueConstraint("account_id", "instrument", name="uq_symbol_map"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument: Mapped[str] = mapped_column(String(32), index=True)  # canonical, e.g. XAUUSD
    account_id: Mapped[int] = mapped_column(ForeignKey("mt5_accounts.id", ondelete="CASCADE"))
    broker_symbol: Mapped[str] = mapped_column(String(64))
    validated: Mapped[bool] = mapped_column(Boolean, default=False)
    validated_at: Mapped[datetime | None] = TS()
    contract_size: Mapped[Decimal | None] = mapped_column(PRICE)
    spec_snapshot: Mapped[dict | None] = mapped_column(JSON)


# --------------------------------------------------------------------------- templates
class TradingTemplate(Base):
    __tablename__ = "trading_templates"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    symbol: Mapped[str] = mapped_column(String(32))
    mode: Mapped[str] = mapped_column(String(32), default="reverse_2")
    tp_mode: Mapped[str | None] = mapped_column(String(16))
    tp_value: Mapped[Decimal | None] = mapped_column(PRICE)
    sl_mode: Mapped[str | None] = mapped_column(String(16))
    sl_value: Mapped[Decimal | None] = mapped_column(PRICE)
    combined_target: Mapped[Decimal | None] = mapped_column(MONEY)
    combined_max_loss: Mapped[Decimal | None] = mapped_column(MONEY)
    max_spread_points: Mapped[int | None] = mapped_column(Integer)
    max_exec_delay_ms: Mapped[int | None] = mapped_column(Integer)
    close_remaining_leg: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    legs: Mapped[list[TradingTemplateAccount]] = relationship(
        cascade="all, delete-orphan", lazy="selectin", order_by="TradingTemplateAccount.priority"
    )


class TradingTemplateAccount(Base):
    __tablename__ = "trading_template_accounts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    template_id: Mapped[int] = mapped_column(ForeignKey("trading_templates.id", ondelete="CASCADE"))
    account_id: Mapped[int | None] = mapped_column(ForeignKey("mt5_accounts.id", ondelete="SET NULL"))
    leg_label: Mapped[str] = mapped_column(String(8))
    side: Mapped[str] = mapped_column(String(4))
    lot: Mapped[Decimal] = mapped_column(VOLUME)
    tp_mode: Mapped[str | None] = mapped_column(String(16))
    tp_value: Mapped[Decimal | None] = mapped_column(PRICE)
    sl_mode: Mapped[str | None] = mapped_column(String(16))
    sl_value: Mapped[Decimal | None] = mapped_column(PRICE)
    priority: Mapped[int] = mapped_column(Integer, default=0)


# --------------------------------------------------------------------------- trading
class TradeGroup(Base):
    __tablename__ = "trade_groups"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    mode: Mapped[str] = mapped_column(String(32))
    instrument: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32), index=True)
    status_reason: Mapped[str | None] = mapped_column(Text)
    is_live: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    combined_target: Mapped[Decimal | None] = mapped_column(MONEY)
    combined_max_loss: Mapped[Decimal | None] = mapped_column(MONEY)
    close_remaining_leg: Mapped[bool] = mapped_column(Boolean, default=True)
    unmatched_policy: Mapped[str] = mapped_column(String(32), default="close_unmatched")
    exec_time_diff_ms: Mapped[float | None] = mapped_column(ExactDecimal(12, 3))
    floating_pnl: Mapped[Decimal | None] = mapped_column(MONEY)
    max_floating_profit: Mapped[Decimal | None] = mapped_column(MONEY)
    max_floating_loss: Mapped[Decimal | None] = mapped_column(MONEY)
    realized_pnl: Mapped[Decimal | None] = mapped_column(MONEY)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    opened_at: Mapped[datetime | None] = TS()
    closed_at: Mapped[datetime | None] = TS()
    orders: Mapped[list[TradeOrder]] = relationship(lazy="selectin", order_by="TradeOrder.id")


class TradeRequest(Base):
    __tablename__ = "trade_requests"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    payload: Mapped[dict] = mapped_column(JSON)
    payload_hash: Mapped[str] = mapped_column(String(64), index=True)
    trade_group_id: Mapped[int | None] = mapped_column(ForeignKey("trade_groups.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(32), default="received")
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class TradeOrder(Base):
    __tablename__ = "trade_orders"
    __table_args__ = (Index("ix_trade_orders_tag", "tag"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trade_group_id: Mapped[int] = mapped_column(ForeignKey("trade_groups.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("mt5_accounts.id"), index=True)
    leg_label: Mapped[str] = mapped_column(String(8))
    purpose: Mapped[str] = mapped_column(String(16), default="open")  # open | close | retry | modify
    tag: Mapped[str] = mapped_column(String(31))  # MT5 comment, max 31 chars
    broker_symbol: Mapped[str] = mapped_column(String(64))
    side: Mapped[str] = mapped_column(String(4))
    requested_volume: Mapped[Decimal] = mapped_column(VOLUME)
    filled_volume: Mapped[Decimal] = mapped_column(VOLUME, default=Decimal("0"))
    requested_price: Mapped[Decimal | None] = mapped_column(PRICE)
    executed_price: Mapped[Decimal | None] = mapped_column(PRICE)
    sl: Mapped[Decimal | None] = mapped_column(PRICE)
    tp: Mapped[Decimal | None] = mapped_column(PRICE)
    order_ticket: Mapped[int | None] = mapped_column(BigInteger)
    deal_ticket: Mapped[int | None] = mapped_column(BigInteger)
    position_ticket: Mapped[int | None] = mapped_column(BigInteger, index=True)
    request_ts: Mapped[datetime | None] = TS()
    response_ts: Mapped[datetime | None] = TS()
    latency_ms: Mapped[float | None] = mapped_column(ExactDecimal(12, 3))
    slippage_points: Mapped[Decimal | None] = mapped_column(PRICE)
    retcode: Mapped[int | None] = mapped_column(Integer)
    broker_comment: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(24))  # pending|filled|partial|rejected|unknown|closed
    protection_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TradeDeal(Base):
    __tablename__ = "trade_deals"
    __table_args__ = (UniqueConstraint("account_id", "deal_ticket", name="uq_deal"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("mt5_accounts.id"), index=True)
    trade_group_id: Mapped[int | None] = mapped_column(ForeignKey("trade_groups.id", ondelete="SET NULL"), index=True)
    deal_ticket: Mapped[int] = mapped_column(BigInteger)
    order_ticket: Mapped[int | None] = mapped_column(BigInteger)
    position_ticket: Mapped[int | None] = mapped_column(BigInteger)
    symbol: Mapped[str] = mapped_column(String(64))
    side: Mapped[str] = mapped_column(String(4))
    entry: Mapped[str] = mapped_column(String(8))  # in | out
    volume: Mapped[Decimal] = mapped_column(VOLUME)
    price: Mapped[Decimal] = mapped_column(PRICE)
    profit: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    commission: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    swap: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    fee: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    comment: Mapped[str | None] = mapped_column(String(64))
    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class TradePosition(Base):
    __tablename__ = "trade_positions"
    __table_args__ = (UniqueConstraint("account_id", "position_ticket", name="uq_position"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("mt5_accounts.id"), index=True)
    trade_group_id: Mapped[int | None] = mapped_column(ForeignKey("trade_groups.id", ondelete="SET NULL"), index=True)
    leg_label: Mapped[str | None] = mapped_column(String(8))
    position_ticket: Mapped[int] = mapped_column(BigInteger)
    symbol: Mapped[str] = mapped_column(String(64))
    side: Mapped[str] = mapped_column(String(4))
    volume: Mapped[Decimal] = mapped_column(VOLUME)
    open_price: Mapped[Decimal] = mapped_column(PRICE)
    sl: Mapped[Decimal | None] = mapped_column(PRICE)
    tp: Mapped[Decimal | None] = mapped_column(PRICE)
    managed: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(16), default="open")
    opened_at: Mapped[datetime | None] = TS()
    closed_at: Mapped[datetime | None] = TS()
    realized_pnl: Mapped[Decimal | None] = mapped_column(MONEY)


class AccountBalanceSnapshot(Base):
    __tablename__ = "account_balance_snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("mt5_accounts.id", ondelete="CASCADE"), index=True)
    balance: Mapped[Decimal] = mapped_column(MONEY)
    credit: Mapped[Decimal] = mapped_column(MONEY)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class EquitySnapshot(Base):
    __tablename__ = "equity_snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("mt5_accounts.id", ondelete="CASCADE"), index=True)
    equity: Mapped[Decimal] = mapped_column(MONEY)
    floating: Mapped[Decimal] = mapped_column(MONEY)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


# --------------------------------------------------------------------------- risk & ops
class RiskSettings(Base):
    __tablename__ = "risk_settings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # singleton row id=1
    max_lot_per_account: Mapped[Decimal] = mapped_column(VOLUME, default=Decimal("5"))
    max_combined_lot: Mapped[Decimal] = mapped_column(VOLUME, default=Decimal("10"))
    max_net_exposure_lots: Mapped[Decimal] = mapped_column(VOLUME, default=Decimal("0.0001"))
    max_open_positions: Mapped[int] = mapped_column(Integer, default=50)
    max_daily_trades: Mapped[int] = mapped_column(Integer, default=200)
    max_spread_points: Mapped[int] = mapped_column(Integer, default=80)
    max_slippage_points: Mapped[int] = mapped_column(Integer, default=50)
    min_free_margin: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("100"))
    min_margin_level_pct: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("200"))
    max_execution_delay_ms: Mapped[int] = mapped_column(Integer, default=1500)
    max_daily_loss: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("1000"))
    daily_profit_target: Mapped[Decimal | None] = mapped_column(MONEY)
    hourly_max_loss: Mapped[Decimal | None] = mapped_column(MONEY)
    hourly_profit_target: Mapped[Decimal | None] = mapped_column(MONEY)
    max_floating_loss: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("1000"))
    min_equity: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    trading_session_start: Mapped[str | None] = mapped_column(String(5))  # "HH:MM" UTC
    trading_session_end: Mapped[str | None] = mapped_column(String(5))
    default_unmatched_policy: Mapped[str] = mapped_column(String(32), default="close_unmatched")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RiskEvent(Base):
    __tablename__ = "risk_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    type: Mapped[str] = mapped_column(String(64), index=True)
    severity: Mapped[str] = mapped_column(String(16))  # info | warning | critical
    account_id: Mapped[int | None] = mapped_column(ForeignKey("mt5_accounts.id", ondelete="SET NULL"))
    trade_group_id: Mapped[int | None] = mapped_column(ForeignKey("trade_groups.id", ondelete="SET NULL"))
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    resolved_at: Mapped[datetime | None] = TS()
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class ExecutionLog(Base):
    __tablename__ = "execution_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    trade_group_id: Mapped[int | None] = mapped_column(ForeignKey("trade_groups.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("mt5_accounts.id", ondelete="SET NULL"))
    level: Mapped[str] = mapped_column(String(16), default="info")
    event: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    type: Mapped[str] = mapped_column(String(64))
    severity: Mapped[str] = mapped_column(String(16), default="info")
    title: Mapped[str] = mapped_column(String(255))
    body: Mapped[str] = mapped_column(Text, default="")
    channels: Mapped[list | None] = mapped_column(JSON)
    delivery: Mapped[dict | None] = mapped_column(JSON)
    read_at: Mapped[datetime | None] = TS()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    entity: Mapped[str | None] = mapped_column(String(64))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    ip: Mapped[str | None] = mapped_column(String(64))
    data: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class ApplicationSetting(Base):
    __tablename__ = "application_settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict | list | str | int | bool | None] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class WorkerHealthStatus(Base):
    __tablename__ = "worker_health_status"
    account_id: Mapped[int] = mapped_column(ForeignKey("mt5_accounts.id", ondelete="CASCADE"), primary_key=True)
    status: Mapped[str] = mapped_column(String(16))  # connected | disconnected | degraded | error
    terminal_connected: Mapped[bool] = mapped_column(Boolean, default=False)
    last_heartbeat_at: Mapped[datetime | None] = TS()
    latency_ms: Mapped[float | None] = mapped_column(ExactDecimal(12, 3))
    details: Mapped[dict | None] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
