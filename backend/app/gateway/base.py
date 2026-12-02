"""Broker gateway contract shared by the demo simulator and the remote Windows MT5 worker.

Every gateway instance represents exactly ONE trading account with its own persistent
connection (one MT5 terminal per account). The execution engine never switches accounts
inside a single terminal.
"""
from __future__ import annotations

import abc
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"

    @property
    def opposite(self) -> Side:
        return Side.SELL if self is Side.BUY else Side.BUY


class FillStatus(StrEnum):
    FILLED = "filled"
    PARTIAL = "partial"
    REJECTED = "rejected"  # definitive broker rejection: nothing was executed
    UNKNOWN = "unknown"  # timeout / connection loss / ambiguous retcode: MUST reconcile


# MT5 trade server return codes (subset used for classification)
class Retcode:
    REQUOTE = 10004
    REJECT = 10006
    CANCEL = 10007
    PLACED = 10008
    DONE = 10009
    DONE_PARTIAL = 10010
    ERROR = 10011
    TIMEOUT = 10012
    INVALID = 10013
    INVALID_VOLUME = 10014
    INVALID_PRICE = 10015
    INVALID_STOPS = 10016
    TRADE_DISABLED = 10017
    MARKET_CLOSED = 10018
    NO_MONEY = 10019
    PRICE_CHANGED = 10020
    PRICE_OFF = 10021
    TOO_MANY_REQUESTS = 10024
    CONNECTION = 10031
    ONLY_REAL = 10032
    LIMIT_ORDERS = 10033
    LIMIT_VOLUME = 10034
    INVALID_FILL = 10030
    # Internal codes (not MT5)
    LOCAL_TIMEOUT = -1
    LOCAL_CONNECTION = -2
    LOCAL_INVALID_SYMBOL = -3

    DEFINITIVE_REJECT = {
        REQUOTE, REJECT, CANCEL, INVALID, INVALID_VOLUME, INVALID_PRICE, INVALID_STOPS,
        TRADE_DISABLED, MARKET_CLOSED, NO_MONEY, PRICE_CHANGED, PRICE_OFF, TOO_MANY_REQUESTS,
        ONLY_REAL, LIMIT_ORDERS, LIMIT_VOLUME, INVALID_FILL, LOCAL_INVALID_SYMBOL,
    }
    TEXT = {
        10004: "Requote", 10006: "Request rejected", 10007: "Request canceled", 10009: "Done",
        10010: "Partially filled", 10011: "Processing error", 10012: "Request timed out",
        10013: "Invalid request", 10014: "Invalid volume", 10015: "Invalid price",
        10016: "Invalid stops", 10017: "Trade disabled", 10018: "Market closed",
        10019: "Insufficient margin", 10020: "Price changed", 10021: "No quotes",
        10024: "Too many requests", 10030: "Invalid filling type", 10031: "No connection",
        -1: "Local timeout (execution status unknown)", -2: "Worker unreachable (status unknown)",
        -3: "Invalid symbol",
    }

    @classmethod
    def classify(cls, code: int, requested: Decimal, filled: Decimal) -> FillStatus:
        if code == cls.DONE:
            return FillStatus.FILLED if filled >= requested else FillStatus.PARTIAL
        if code == cls.DONE_PARTIAL:
            return FillStatus.PARTIAL
        if code in cls.DEFINITIVE_REJECT:
            return FillStatus.REJECTED
        return FillStatus.UNKNOWN


def _ser(v: Any) -> Any:
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, StrEnum):
        return v.value
    return v


class Serializable:
    def to_dict(self) -> dict:
        return {k: _ser(v) for k, v in asdict(self).items()}  # type: ignore[arg-type]

    @classmethod
    def from_dict(cls, d: dict):
        kwargs = {}
        for f in fields(cls):  # type: ignore[arg-type]
            if f.name not in d:
                continue
            v = d[f.name]
            t = str(f.type)
            if v is not None and "Decimal" in t:
                v = Decimal(str(v))
            elif v is not None and "datetime" in t and isinstance(v, str):
                v = datetime.fromisoformat(v)
            elif v is not None and t.startswith("Side"):
                v = Side(v)
            kwargs[f.name] = v
        return cls(**kwargs)


@dataclass
class SymbolSpec(Serializable):
    name: str
    digits: int
    point: Decimal
    tick_size: Decimal
    tick_value: Decimal  # value of one tick move for 1.0 lot, in account currency
    contract_size: Decimal
    volume_min: Decimal
    volume_max: Decimal
    volume_step: Decimal
    stops_level: int  # minimum SL/TP distance in points
    freeze_level: int
    currency_base: str
    currency_profit: str
    currency_margin: str
    trade_allowed: bool = True
    session_open: bool = True


@dataclass
class Tick(Serializable):
    symbol: str
    bid: Decimal
    ask: Decimal
    time: datetime


@dataclass
class AccountSnapshot(Serializable):
    login: int
    server: str
    currency: str
    balance: Decimal
    credit: Decimal
    equity: Decimal
    profit: Decimal
    margin: Decimal
    margin_free: Decimal
    margin_level: Decimal | None
    leverage: int
    trade_allowed: bool
    hedging_allowed: bool = True
    trade_mode: str = "unknown"  # demo | contest | real | unknown (from MT5 ACCOUNT_TRADE_MODE_*)


@dataclass
class OrderRequest(Serializable):
    symbol: str
    side: Side
    volume: Decimal
    tag: str  # unique per leg; stored in MT5 comment for reconciliation
    magic: int
    sl: Decimal | None = None
    tp: Decimal | None = None
    deviation: int = 20
    price: Decimal | None = None  # reference price (market orders fill at current price)
    position: int | None = None  # set when closing a position


@dataclass
class OrderCheck(Serializable):
    ok: bool
    retcode: int
    comment: str
    margin: Decimal | None = None
    margin_free_after: Decimal | None = None


@dataclass
class OrderResult(Serializable):
    retcode: int
    comment: str
    volume_filled: Decimal = Decimal("0")
    price: Decimal | None = None
    order: int | None = None
    deal: int | None = None
    position: int | None = None
    request_id: int | None = None


@dataclass
class Position(Serializable):
    ticket: int
    symbol: str
    side: Side
    volume: Decimal
    price_open: Decimal
    price_current: Decimal
    sl: Decimal | None
    tp: Decimal | None
    profit: Decimal
    swap: Decimal
    commission: Decimal
    magic: int
    comment: str
    time: datetime


@dataclass
class Deal(Serializable):
    ticket: int
    order: int | None
    position: int | None
    symbol: str
    side: Side
    entry: str  # in | out
    volume: Decimal
    price: Decimal
    profit: Decimal
    commission: Decimal
    swap: Decimal
    fee: Decimal
    magic: int
    comment: str
    time: datetime
    reason: str = "client"  # client | sl | tp | so (stop-out) | expert


@dataclass
class HealthInfo(Serializable):
    connected: bool
    terminal_connected: bool
    trade_allowed: bool
    ping_ms: float | None = None
    details: dict = field(default_factory=dict)


class GatewayError(Exception):
    """Raised when the gateway cannot be reached. Callers must treat order state as UNKNOWN."""


class BrokerGateway(abc.ABC):
    account_id: int

    @abc.abstractmethod
    async def connect(self, login: int, password: str, server: str, terminal_path: str | None) -> HealthInfo: ...

    @abc.abstractmethod
    async def disconnect(self) -> None: ...

    @abc.abstractmethod
    async def health(self) -> HealthInfo: ...

    @abc.abstractmethod
    async def account_info(self) -> AccountSnapshot: ...

    @abc.abstractmethod
    async def symbol_spec(self, symbol: str) -> SymbolSpec: ...

    @abc.abstractmethod
    async def tick(self, symbol: str) -> Tick: ...

    @abc.abstractmethod
    async def calc_profit(self, side: Side, symbol: str, volume: Decimal, price_open: Decimal,
                          price_close: Decimal) -> Decimal: ...

    @abc.abstractmethod
    async def calc_margin(self, side: Side, symbol: str, volume: Decimal, price: Decimal) -> Decimal: ...

    @abc.abstractmethod
    async def order_check(self, req: OrderRequest) -> OrderCheck: ...

    @abc.abstractmethod
    async def order_send(self, req: OrderRequest) -> OrderResult: ...

    @abc.abstractmethod
    async def positions(self, symbol: str | None = None) -> list[Position]: ...

    @abc.abstractmethod
    async def deals_by_tag(self, tag: str, since: datetime) -> list[Deal]: ...

    async def deals_since(self, since: datetime) -> list[Deal]:
        """Optional: all deals since timestamp for comment-stripped reconciliation. Default empty."""
        return []

    @abc.abstractmethod
    async def deals_by_position(self, position: int) -> list[Deal]: ...

    @abc.abstractmethod
    async def modify_position(self, ticket: int, sl: Decimal | None, tp: Decimal | None) -> OrderResult: ...

    @abc.abstractmethod
    async def close_position(self, ticket: int, volume: Decimal | None, tag: str, magic: int,
                             deviation: int) -> OrderResult: ...
