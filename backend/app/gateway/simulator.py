"""Demo-mode broker simulator.

Simulates a shared market, multiple brokers with different symbol names, spreads,
commissions, leverage and account currencies, plus injectable failures (rejections,
timeouts after execution, partial fills, disconnections, market closure).

Simulated broker state lives in a module-level registry keyed by (server, login) so that
restarting the application (new gateway objects) reattaches to the same "broker-side"
positions, exactly as a real broker would retain them.
"""
from __future__ import annotations

import asyncio
import itertools
import random
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from app.gateway.base import (
    AccountSnapshot,
    BrokerGateway,
    Deal,
    GatewayError,
    HealthInfo,
    OrderCheck,
    OrderRequest,
    OrderResult,
    Position,
    Retcode,
    Side,
    SymbolSpec,
    Tick,
)

D = Decimal


@dataclass
class Instrument:
    name: str
    base: str
    quote: str
    price: Decimal
    digits: int
    contract_size: Decimal
    spread_points: int
    vol_points: int  # random-walk step size in points per second
    volume_min: Decimal = D("0.01")
    volume_max: Decimal = D("100")
    volume_step: Decimal = D("0.01")
    stops_level: int = 0

    @property
    def point(self) -> Decimal:
        return D(1).scaleb(-self.digits)


def _default_instruments() -> dict[str, Instrument]:
    return {
        "XAUUSD": Instrument("XAUUSD", "XAU", "USD", D("2650.00"), 2, D("100"), 20, 30, stops_level=10),
        "EURUSD": Instrument("EURUSD", "EUR", "USD", D("1.08500"), 5, D("100000"), 10, 5),
        "GBPUSD": Instrument("GBPUSD", "GBP", "USD", D("1.27000"), 5, D("100000"), 12, 6),
        "USDJPY": Instrument("USDJPY", "USD", "JPY", D("150.000"), 3, D("100000"), 12, 6),
        "BTCUSD": Instrument("BTCUSD", "BTC", "USD", D("95000.00"), 2, D("1"), 2500, 1500,
                             volume_max=D("10")),
        "USDINR": Instrument("USDINR", "USD", "INR", D("84.5000"), 4, D("100000"), 20, 5),
    }


class SimMarket:
    def __init__(self, seed: int | None = None):
        self.instruments = _default_instruments()
        self.rng = random.Random(seed)
        self.frozen = False
        self._last = datetime.now(timezone.utc)
        self.tick_time: datetime = self._last
        self.stale = False

    def advance(self) -> None:
        now = datetime.now(timezone.utc)
        if self.stale:
            return
        elapsed = (now - self._last).total_seconds()
        self._last = now
        self.tick_time = now
        if self.frozen or elapsed <= 0:
            return
        for ins in self.instruments.values():
            steps = self.rng.gauss(0, ins.vol_points * max(elapsed, 0.001) ** 0.5)
            ins.price = max(ins.point, (ins.price + D(int(steps)) * ins.point))

    def set_mid(self, name: str, price: Decimal | str) -> None:
        self.instruments[name].price = D(str(price))
        self.tick_time = datetime.now(timezone.utc)

    def bid_ask(self, name: str, spread_mult: Decimal = D(1)) -> tuple[Decimal, Decimal]:
        ins = self.instruments[name]
        half = (D(ins.spread_points) * spread_mult / 2).to_integral_value(ROUND_HALF_UP) * ins.point
        return ins.price - half, ins.price + half

    def convert(self, amount: Decimal, frm: str, to: str) -> Decimal:
        if frm == to or amount == 0:
            return amount
        for ins in self.instruments.values():
            if ins.base == frm and ins.quote == to:
                return amount * ins.price
            if ins.base == to and ins.quote == frm:
                return amount / ins.price
        # cross via USD
        if frm != "USD" and to != "USD":
            return self.convert(self.convert(amount, frm, "USD"), "USD", to)
        raise ValueError(f"no conversion path {frm}->{to}")


@dataclass
class SimAccountState:
    login: int
    server: str
    currency: str = "USD"
    balance: Decimal = D("10000")
    credit: Decimal = D("0")
    leverage: int = 100
    commission_per_lot: Decimal = D("3.5")  # per side, account currency
    spread_mult: Decimal = D("1")
    symbols: dict[str, str] = field(default_factory=dict)  # broker symbol -> instrument
    positions: dict[int, Position] = field(default_factory=dict)
    deals: list[Deal] = field(default_factory=list)
    faults: deque = field(default_factory=deque)
    connected: bool = False
    market_closed: bool = False
    trade_allowed: bool = True
    slippage_points_max: int = 0
    tickets: itertools.count = field(default_factory=lambda: itertools.count(1000001))


DEFAULT_BROKER_SYMBOLS = {
    "XAUUSD": "XAUUSD", "GOLD": "XAUUSD", "XAUUSDm": "XAUUSD", "XAUUSD.pro": "XAUUSD",
    "EURUSD": "EURUSD", "EURUSDm": "EURUSD", "GBPUSD": "GBPUSD", "USDJPY": "USDJPY",
    "BTCUSD": "BTCUSD", "USDINR": "USDINR",
}


class SimRegistry:
    def __init__(self, seed: int | None = None):
        self.market = SimMarket(seed)
        self.accounts: dict[tuple[str, int], SimAccountState] = {}

    def account(self, server: str, login: int) -> SimAccountState:
        key = (server, login)
        if key not in self.accounts:
            st = SimAccountState(login=login, server=server, symbols=dict(DEFAULT_BROKER_SYMBOLS))
            # Deterministic per-broker variation
            if "B" in server.upper()[-2:]:
                st.spread_mult = D("1.2")
            self.accounts[key] = st
        return self.accounts[key]

    def reset(self, seed: int | None = None) -> None:
        self.__init__(seed)  # type: ignore[misc]


REGISTRY = SimRegistry()


class SimulatedGateway(BrokerGateway):
    def __init__(self, account_id: int, server: str, login: int, currency: str = "USD",
                 latency_ms: tuple[int, int] = (15, 60), registry: SimRegistry | None = None):
        self.account_id = account_id
        self.reg = registry or REGISTRY
        self.state = self.reg.account(server, login)
        self.state.currency = currency
        self.latency_ms = latency_ms
        self.rng = random.Random()

    # ------------------------------------------------------------------ helpers
    @property
    def market(self) -> SimMarket:
        return self.reg.market

    async def _latency(self) -> None:
        lo, hi = self.latency_ms
        if hi > 0:
            await asyncio.sleep(self.rng.uniform(lo, hi) / 1000)

    def _require_connected(self) -> None:
        if not self.state.connected:
            raise GatewayError("terminal not connected")

    def _ins(self, symbol: str) -> Instrument:
        name = self.state.symbols.get(symbol)
        if not name:
            raise KeyError(symbol)
        return self.market.instruments[name]

    def _prices(self, symbol: str) -> tuple[Decimal, Decimal]:
        return self.market.bid_ask(self._ins(symbol).name, self.state.spread_mult)

    def _profit(self, side: Side, symbol: str, volume: Decimal, open_: Decimal, close: Decimal) -> Decimal:
        ins = self._ins(symbol)
        diff = (close - open_) if side == Side.BUY else (open_ - close)
        gross = diff * ins.contract_size * volume
        return self.market.convert(gross, ins.quote, self.state.currency).quantize(D("0.01"))

    def _margin(self, symbol: str, volume: Decimal, price: Decimal) -> Decimal:
        ins = self._ins(symbol)
        m = volume * ins.contract_size * price / D(self.state.leverage)
        return self.market.convert(m, ins.quote, self.state.currency).quantize(D("0.01"))

    def _mark_to_market(self) -> None:
        self.market.advance()
        for pos in list(self.state.positions.values()):
            bid, ask = self._prices(pos.symbol)
            cur = bid if pos.side == Side.BUY else ask
            pos.price_current = cur
            pos.profit = self._profit(pos.side, pos.symbol, pos.volume, pos.price_open, cur)
            hit = None
            if pos.sl is not None and ((pos.side == Side.BUY and cur <= pos.sl) or (pos.side == Side.SELL and cur >= pos.sl)):
                hit = "sl"
            elif pos.tp is not None and ((pos.side == Side.BUY and cur >= pos.tp) or (pos.side == Side.SELL and cur <= pos.tp)):
                hit = "tp"
            if hit:
                self._close(pos, pos.volume, cur, pos.comment, reason=hit)

    def _floating(self) -> Decimal:
        return sum((p.profit + p.swap for p in self.state.positions.values()), D(0))

    def _used_margin(self) -> Decimal:
        return sum((self._margin(p.symbol, p.volume, p.price_open) for p in self.state.positions.values()), D(0))

    def _close(self, pos: Position, volume: Decimal, price: Decimal, comment: str, reason: str = "client") -> Deal:
        st = self.state
        profit = self._profit(pos.side, pos.symbol, volume, pos.price_open, price)
        commission = -(st.commission_per_lot * volume).quantize(D("0.01"))
        deal = Deal(ticket=next(st.tickets), order=next(st.tickets), position=pos.ticket, symbol=pos.symbol,
                    side=pos.side.opposite, entry="out", volume=volume, price=price, profit=profit,
                    commission=commission, swap=D(0), fee=D(0), magic=pos.magic, comment=comment,
                    time=datetime.now(timezone.utc), reason=reason)
        st.deals.append(deal)
        st.balance += profit + commission
        if volume >= pos.volume:
            del st.positions[pos.ticket]
        else:
            pos.volume -= volume
        return deal

    def _validate_volume(self, ins: Instrument, volume: Decimal) -> bool:
        if volume < ins.volume_min or volume > ins.volume_max:
            return False
        return (volume / ins.volume_step) == (volume / ins.volume_step).to_integral_value()

    def _validate_stops(self, ins: Instrument, side: Side, price: Decimal, sl: Decimal | None, tp: Decimal | None) -> bool:
        min_dist = D(ins.stops_level) * ins.point
        if side == Side.BUY:
            if sl is not None and not (sl < price and price - sl >= min_dist):
                return False
            if tp is not None and not (tp > price and tp - price >= min_dist):
                return False
        else:
            if sl is not None and not (sl > price and sl - price >= min_dist):
                return False
            if tp is not None and not (tp < price and price - tp >= min_dist):
                return False
        return True

    # ------------------------------------------------------------------ gateway API
    async def connect(self, login, password, server, terminal_path) -> HealthInfo:
        await self._latency()
        if "fault:connect" in self.state.faults:
            self.state.faults.remove("fault:connect")
            raise GatewayError("authorization failed")
        self.state.connected = True
        return await self.health()

    async def disconnect(self) -> None:
        self.state.connected = False

    async def health(self) -> HealthInfo:
        t0 = asyncio.get_running_loop().time()
        await self._latency()
        if not self.state.connected:
            raise GatewayError("terminal not connected")
        return HealthInfo(connected=True, terminal_connected=True, trade_allowed=self.state.trade_allowed,
                          ping_ms=round((asyncio.get_running_loop().time() - t0) * 1000, 2))

    async def account_info(self) -> AccountSnapshot:
        self._require_connected()
        self._mark_to_market()
        st = self.state
        floating = self._floating()
        margin = self._used_margin()
        equity = st.balance + st.credit + floating
        return AccountSnapshot(
            login=st.login, server=st.server, currency=st.currency, balance=st.balance, credit=st.credit,
            equity=equity, profit=floating, margin=margin, margin_free=equity - margin,
            margin_level=(equity / margin * 100).quantize(D("0.01")) if margin > 0 else None,
            leverage=st.leverage, trade_allowed=st.trade_allowed, trade_mode="demo")

    async def symbol_spec(self, symbol: str) -> SymbolSpec:
        self._require_connected()
        try:
            ins = self._ins(symbol)
        except KeyError:
            raise ValueError(f"symbol {symbol} not found") from None
        tick_value = self.market.convert(ins.point * ins.contract_size, ins.quote, self.state.currency)
        return SymbolSpec(
            name=symbol, digits=ins.digits, point=ins.point, tick_size=ins.point, tick_value=tick_value,
            contract_size=ins.contract_size, volume_min=ins.volume_min, volume_max=ins.volume_max,
            volume_step=ins.volume_step, stops_level=ins.stops_level, freeze_level=0,
            currency_base=ins.base, currency_profit=ins.quote, currency_margin=ins.quote,
            trade_allowed=self.state.trade_allowed, session_open=not self.state.market_closed)

    async def tick(self, symbol: str) -> Tick:
        self._require_connected()
        self._mark_to_market()
        bid, ask = self._prices(symbol)
        return Tick(symbol=symbol, bid=bid, ask=ask, time=self.market.tick_time)

    async def calc_profit(self, side, symbol, volume, price_open, price_close) -> Decimal:
        return self._profit(side, symbol, volume, price_open, price_close)

    async def calc_margin(self, side, symbol, volume, price) -> Decimal:
        return self._margin(symbol, volume, price)

    async def order_check(self, req: OrderRequest) -> OrderCheck:
        self._require_connected()
        await self._latency()
        try:
            ins = self._ins(req.symbol)
        except KeyError:
            return OrderCheck(False, Retcode.INVALID, "Invalid symbol")
        if self.state.market_closed:
            return OrderCheck(False, Retcode.MARKET_CLOSED, "Market closed")
        if not self._validate_volume(ins, req.volume):
            return OrderCheck(False, Retcode.INVALID_VOLUME, "Invalid volume")
        bid, ask = self._prices(req.symbol)
        price = ask if req.side == Side.BUY else bid
        if not self._validate_stops(ins, req.side, price, req.sl, req.tp):
            return OrderCheck(False, Retcode.INVALID_STOPS, "Invalid stops")
        acct = await self.account_info()
        margin = self._margin(req.symbol, req.volume, price)
        free_after = acct.margin_free - margin
        if free_after < 0:
            return OrderCheck(False, Retcode.NO_MONEY, "No money", margin, free_after)
        return OrderCheck(True, 0, "Done", margin, free_after)

    async def order_send(self, req: OrderRequest) -> OrderResult:
        if not self.state.connected:
            raise GatewayError("terminal not connected")
        fault = self.state.faults.popleft() if self.state.faults else None
        await self._latency()
        if fault == "disconnect":
            self.state.connected = False
            raise GatewayError("connection lost before send")
        if fault == "timeout_rejected":
            await asyncio.sleep(0.05)
            raise GatewayError("request timed out")
        if fault and fault.startswith("reject:"):
            code = int(fault.split(":")[1])
            return OrderResult(code, Retcode.TEXT.get(code, "rejected"))
        check = await self.order_check(req)
        if not check.ok:
            return OrderResult(check.retcode, check.comment)
        ins = self._ins(req.symbol)
        bid, ask = self._prices(req.symbol)
        price = ask if req.side == Side.BUY else bid
        if self.state.slippage_points_max:
            slip = self.rng.randint(0, self.state.slippage_points_max) * ins.point
            price = price + slip if req.side == Side.BUY else price - slip
        volume = req.volume
        retcode = Retcode.DONE
        if fault and fault.startswith("partial:"):
            frac = D(fault.split(":")[1])
            volume = max(ins.volume_min, (req.volume * frac / ins.volume_step).to_integral_value() * ins.volume_step)
            retcode = Retcode.DONE_PARTIAL
        st = self.state
        ticket = next(st.tickets)
        commission = -(st.commission_per_lot * volume).quantize(D("0.01"))
        now = datetime.now(timezone.utc)
        pos = Position(ticket=ticket, symbol=req.symbol, side=req.side, volume=volume, price_open=price,
                       price_current=price, sl=req.sl, tp=req.tp, profit=D(0), swap=D(0), commission=commission,
                       magic=req.magic, comment=req.tag, time=now)
        st.positions[ticket] = pos
        deal = Deal(ticket=next(st.tickets), order=ticket, position=ticket, symbol=req.symbol, side=req.side,
                    entry="in", volume=volume, price=price, profit=D(0), commission=commission, swap=D(0),
                    fee=D(0), magic=req.magic, comment=req.tag, time=now)
        st.deals.append(deal)
        st.balance += commission
        if fault in ("timeout_filled", "unknown_filled"):
            # Executed at the broker but the response is lost / ambiguous.
            if fault == "timeout_filled":
                raise GatewayError("response timed out")
            return OrderResult(Retcode.ERROR, "Processing error")
        return OrderResult(retcode, Retcode.TEXT[retcode], volume, price, ticket, deal.ticket, ticket)

    async def positions(self, symbol: str | None = None) -> list[Position]:
        self._require_connected()
        await self._latency()
        self._mark_to_market()
        return [Position.from_dict(p.to_dict()) for p in self.state.positions.values()
                if symbol is None or p.symbol == symbol]

    async def deals_by_tag(self, tag: str, since: datetime) -> list[Deal]:
        self._require_connected()
        await self._latency()
        return [d for d in self.state.deals if d.comment == tag and d.time >= since]

    async def deals_since(self, since: datetime) -> list[Deal]:
        self._require_connected()
        await self._latency()
        return [d for d in self.state.deals if d.time >= since]

    async def deals_by_position(self, position: int) -> list[Deal]:
        self._require_connected()
        self._mark_to_market()
        return [d for d in self.state.deals if d.position == position]

    async def modify_position(self, ticket: int, sl, tp) -> OrderResult:
        self._require_connected()
        await self._latency()
        pos = self.state.positions.get(ticket)
        if not pos:
            return OrderResult(Retcode.INVALID, "Position not found")
        ins = self._ins(pos.symbol)
        bid, ask = self._prices(pos.symbol)
        cur = bid if pos.side == Side.BUY else ask
        if not self._validate_stops(ins, pos.side, cur, sl, tp):
            return OrderResult(Retcode.INVALID_STOPS, "Invalid stops")
        pos.sl, pos.tp = sl, tp
        return OrderResult(Retcode.DONE, "Done", position=ticket)

    async def close_position(self, ticket, volume, tag, magic, deviation) -> OrderResult:
        if not self.state.connected:
            raise GatewayError("terminal not connected")
        fault = self.state.faults[0] if self.state.faults and self.state.faults[0].startswith("close_") else None
        if fault:
            self.state.faults.popleft()
        await self._latency()
        self._mark_to_market()
        pos = self.state.positions.get(ticket)
        if not pos:
            return OrderResult(Retcode.INVALID, "Position not found")
        if fault == "close_reject":
            return OrderResult(Retcode.REJECT, "Request rejected")
        if self.state.market_closed:
            return OrderResult(Retcode.MARKET_CLOSED, "Market closed")
        vol = volume or pos.volume
        bid, ask = self._prices(pos.symbol)
        price = bid if pos.side == Side.BUY else ask
        deal = self._close(pos, vol, price, tag)
        if fault == "close_timeout":
            raise GatewayError("response timed out")
        return OrderResult(Retcode.DONE, "Done", vol, price, deal.order, deal.ticket, ticket)
