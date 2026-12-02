"""MetaTrader 5 bridge: wraps the official `MetaTrader5` Python package for ONE terminal/account.

The MetaTrader5 package is synchronous and not thread-safe, so every call runs on a single
dedicated thread. One worker process = one MT5 terminal = one trading account.
"""
from __future__ import annotations

import asyncio
import importlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal


def D(x, digits: int | None = None) -> str:  # noqa: N802
    if x is None:
        return None  # type: ignore[return-value]
    if digits is not None:
        x = round(float(x), digits)
    return str(Decimal(repr(float(x))) if isinstance(x, float) else Decimal(x))


class BridgeError(Exception):
    pass


class MT5Bridge:
    def __init__(self, mt5_module=None):
        self.mt5 = mt5_module or importlib.import_module("MetaTrader5")
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mt5")
        self.login: int | None = None
        self.server: str | None = None
        self._commission_cache: dict[int, float] = {}

    async def call(self, fn, *args, **kwargs):
        return await asyncio.get_running_loop().run_in_executor(self.pool, lambda: fn(*args, **kwargs))

    def _err(self, what: str) -> BridgeError:
        code, msg = self.mt5.last_error()
        return BridgeError(f"{what} failed: {code} {msg}")

    # ------------------------------------------------------------------ connection
    def _connect(self, login: int, password: str, server: str, terminal_path: str | None) -> dict:
        kwargs = dict(login=int(login), password=password, server=server, timeout=60000)
        if terminal_path:
            kwargs["path"] = terminal_path
            kwargs["portable"] = True
        if not self.mt5.initialize(**kwargs):
            raise self._err("initialize")
        info = self.mt5.account_info()
        if info is None or int(info.login) != int(login):
            self.mt5.shutdown()
            raise BridgeError("terminal connected to an unexpected account")
        self.login, self.server = int(login), server
        return self._health()

    async def connect(self, login, password, server, terminal_path=None) -> dict:
        return await self.call(self._connect, login, password, server, terminal_path)

    async def disconnect(self) -> None:
        await self.call(self.mt5.shutdown)

    def _health(self) -> dict:
        ti = self.mt5.terminal_info()
        ai = self.mt5.account_info()
        if ti is None or ai is None:
            raise self._err("terminal_info")
        return {"connected": True, "terminal_connected": bool(ti.connected),
                "trade_allowed": bool(ti.trade_allowed and ai.trade_allowed),
                "ping_ms": round(getattr(ti, "ping_last", 0) / 1000, 2), "details": {"build": getattr(ti, "build", None)}}

    async def health(self) -> dict:
        return await self.call(self._health)

    # ------------------------------------------------------------------ account & symbols
    def _trade_mode_name(self, a) -> str:
        mode = int(getattr(a, "trade_mode", -1))
        demo = getattr(self.mt5, "ACCOUNT_TRADE_MODE_DEMO", 0)
        contest = getattr(self.mt5, "ACCOUNT_TRADE_MODE_CONTEST", 1)
        real = getattr(self.mt5, "ACCOUNT_TRADE_MODE_REAL", 2)
        return {demo: "demo", contest: "contest", real: "real"}.get(mode, "unknown")

    def _assert_expected_account(self) -> None:
        """Refuse trading if the terminal is no longer on the account we connected."""
        a = self.mt5.account_info()
        if a is None:
            raise self._err("account_info")
        if self.login is not None and int(a.login) != int(self.login):
            raise BridgeError(f"terminal login mismatch: expected {self.login}, got {a.login}")
        if self.server and getattr(a, "server", None) and str(a.server) != str(self.server):
            raise BridgeError(f"terminal server mismatch: expected {self.server}, got {a.server}")

    def _account(self) -> dict:
        a = self.mt5.account_info()
        if a is None:
            raise self._err("account_info")
        return {"login": a.login, "server": a.server, "currency": a.currency, "balance": D(a.balance),
                "credit": D(a.credit), "equity": D(a.equity), "profit": D(a.profit), "margin": D(a.margin),
                "margin_free": D(a.margin_free), "margin_level": D(a.margin_level) if a.margin else None,
                "leverage": a.leverage, "trade_allowed": bool(a.trade_allowed),
                "hedging_allowed": a.margin_mode == getattr(self.mt5, "ACCOUNT_MARGIN_MODE_RETAIL_HEDGING", 2),
                "trade_mode": self._trade_mode_name(a)}

    async def account_info(self) -> dict:
        return await self.call(self._account)

    def _symbol(self, symbol: str):
        if not self.mt5.symbol_select(symbol, True):
            raise ValueError(f"symbol {symbol} not found")
        info = self.mt5.symbol_info(symbol)
        if info is None:
            raise ValueError(f"symbol {symbol} not found")
        return info

    def _spec(self, symbol: str) -> dict:
        s = self._symbol(symbol)
        disabled = getattr(self.mt5, "SYMBOL_TRADE_MODE_DISABLED", 0)
        close_only = getattr(self.mt5, "SYMBOL_TRADE_MODE_CLOSEONLY", 3)
        return {"name": s.name, "digits": s.digits, "point": D(s.point), "tick_size": D(s.trade_tick_size),
                "tick_value": D(s.trade_tick_value), "contract_size": D(s.trade_contract_size),
                "volume_min": D(s.volume_min), "volume_max": D(s.volume_max), "volume_step": D(s.volume_step),
                "stops_level": int(s.trade_stops_level), "freeze_level": int(s.trade_freeze_level),
                "currency_base": s.currency_base, "currency_profit": s.currency_profit,
                "currency_margin": s.currency_margin, "trade_allowed": s.trade_mode not in (disabled, close_only),
                "session_open": s.trade_mode != disabled}

    async def symbol_spec(self, symbol: str) -> dict:
        return await self.call(self._spec, symbol)

    def _tick(self, symbol: str) -> dict:
        self._symbol(symbol)
        t = self.mt5.symbol_info_tick(symbol)
        if t is None:
            raise self._err("symbol_info_tick")
        digits = self.mt5.symbol_info(symbol).digits
        return {"symbol": symbol, "bid": D(t.bid, digits), "ask": D(t.ask, digits),
                "time": datetime.fromtimestamp(t.time_msc / 1000, tz=timezone.utc).isoformat()}

    async def tick(self, symbol: str) -> dict:
        return await self.call(self._tick, symbol)

    def _otype(self, side: str):
        return self.mt5.ORDER_TYPE_BUY if side == "BUY" else self.mt5.ORDER_TYPE_SELL

    async def calc_profit(self, side, symbol, volume, price_open, price_close) -> str:
        def run():
            v = self.mt5.order_calc_profit(self._otype(side), symbol, float(volume), float(price_open), float(price_close))
            if v is None:
                raise self._err("order_calc_profit")
            return D(round(v, 2))
        return await self.call(run)

    async def calc_margin(self, side, symbol, volume, price) -> str:
        def run():
            v = self.mt5.order_calc_margin(self._otype(side), symbol, float(volume), float(price))
            if v is None:
                raise self._err("order_calc_margin")
            return D(round(v, 2))
        return await self.call(run)

    # ------------------------------------------------------------------ orders
    def _filling(self, symbol: str) -> int:
        mode = self._symbol(symbol).filling_mode
        if mode & 1:
            return self.mt5.ORDER_FILLING_FOK
        if mode & 2:
            return self.mt5.ORDER_FILLING_IOC
        return self.mt5.ORDER_FILLING_RETURN

    def _build(self, r: dict) -> dict:
        tick = self.mt5.symbol_info_tick(r["symbol"])
        if tick is None:
            raise self._err("symbol_info_tick")
        price = tick.ask if r["side"] == "BUY" else tick.bid
        req = {"action": self.mt5.TRADE_ACTION_DEAL, "symbol": r["symbol"], "volume": float(r["volume"]),
               "type": self._otype(r["side"]), "price": price, "deviation": int(r.get("deviation") or 20),
               "magic": int(r["magic"]), "comment": str(r["tag"])[:31], "type_time": self.mt5.ORDER_TIME_GTC,
               "type_filling": self._filling(r["symbol"])}
        if r.get("sl") is not None:
            req["sl"] = float(r["sl"])
        if r.get("tp") is not None:
            req["tp"] = float(r["tp"])
        if r.get("position"):
            req["position"] = int(r["position"])
        return req

    def _result(self, res) -> dict:
        if res is None:
            # order_send returned nothing: status is UNKNOWN, the backend will reconcile
            return {"retcode": 10011, "comment": f"no result: {self.mt5.last_error()}"}
        return {"retcode": res.retcode, "comment": res.comment, "volume_filled": D(res.volume),
                "price": D(res.price) if res.price else None, "order": res.order or None, "deal": res.deal or None,
                "position": (res.order or None) if res.retcode in (10009, 10010) else None,
                "request_id": res.request_id}

    async def order_check(self, r: dict) -> dict:
        def run():
            self._assert_expected_account()
            res = self.mt5.order_check(self._build(r))
            if res is None:
                return {"ok": False, "retcode": -1, "comment": str(self.mt5.last_error())}
            return {"ok": res.retcode == 0, "retcode": res.retcode, "comment": res.comment,
                    "margin": D(res.margin), "margin_free_after": D(res.margin_free)}
        return await self.call(run)

    async def order_send(self, r: dict) -> dict:
        def run():
            self._assert_expected_account()
            out = self._result(self.mt5.order_send(self._build(r)))
            # In hedging mode the position ticket equals the opening order ticket; confirm via deal.
            if out.get("deal"):
                deals = self.mt5.history_deals_get(ticket=int(out["deal"]))
                if deals:
                    out["position"] = deals[0].position_id
            return out
        return await self.call(run)

    # ------------------------------------------------------------------ positions & deals
    def _entry_commission(self, ticket: int) -> float:
        if ticket not in self._commission_cache:
            deals = self.mt5.history_deals_get(position=ticket) or []
            self._commission_cache[ticket] = sum(d.commission for d in deals if d.entry == self.mt5.DEAL_ENTRY_IN)
        return self._commission_cache[ticket]

    def _pos(self, p) -> dict:
        return {"ticket": p.ticket, "symbol": p.symbol, "side": "BUY" if p.type == self.mt5.POSITION_TYPE_BUY else "SELL",
                "volume": D(p.volume), "price_open": D(p.price_open), "price_current": D(p.price_current),
                "sl": D(p.sl) if p.sl else None, "tp": D(p.tp) if p.tp else None, "profit": D(p.profit),
                "swap": D(p.swap), "commission": D(self._entry_commission(p.ticket)), "magic": p.magic,
                "comment": p.comment, "time": datetime.fromtimestamp(p.time, tz=timezone.utc).isoformat()}

    async def positions(self, symbol: str | None = None) -> list[dict]:
        def run():
            ps = self.mt5.positions_get(symbol=symbol) if symbol else self.mt5.positions_get()
            if ps is None:
                code, _ = self.mt5.last_error()
                if code != 1:  # RES_S_OK with no positions returns empty tuple, None means error
                    raise self._err("positions_get")
                ps = ()
            return [self._pos(p) for p in ps]
        return await self.call(run)

    _REASONS = {0: "client", 1: "mobile", 2: "web", 3: "expert", 4: "sl", 5: "tp", 6: "so"}

    def _deal(self, d) -> dict:
        entry = {0: "in", 1: "out", 2: "inout", 3: "out"}.get(d.entry, "out")
        return {"ticket": d.ticket, "order": d.order or None, "position": d.position_id or None, "symbol": d.symbol,
                "side": "BUY" if d.type == self.mt5.DEAL_TYPE_BUY else "SELL", "entry": entry, "volume": D(d.volume),
                "price": D(d.price), "profit": D(d.profit), "commission": D(d.commission), "swap": D(d.swap),
                "fee": D(getattr(d, "fee", 0.0)), "magic": d.magic, "comment": d.comment,
                "time": datetime.fromtimestamp(d.time_msc / 1000, tz=timezone.utc).isoformat(),
                "reason": self._REASONS.get(d.reason, "other")}

    async def deals_by_tag(self, tag: str, since: str) -> list[dict]:
        def run():
            start = datetime.fromisoformat(since) - timedelta(minutes=1)
            end = datetime.now(timezone.utc) + timedelta(days=1)  # server time may be ahead of UTC
            deals = self.mt5.history_deals_get(start, end) or []
            exact = [self._deal(d) for d in deals if d.comment == tag]
            if exact:
                return exact
            # Brokers sometimes truncate or alter comments; match unique tag prefix (≤31 chars stored).
            prefix = tag[:24]
            return [self._deal(d) for d in deals if d.comment and (
                d.comment == tag or d.comment.startswith(prefix) or tag.startswith(d.comment))]
        return await self.call(run)

    async def deals_since(self, since: str) -> list[dict]:
        """All deals in a time window (for comment-stripped reconciliation fallback)."""
        def run():
            start = datetime.fromisoformat(since) - timedelta(minutes=2)
            end = datetime.now(timezone.utc) + timedelta(days=1)
            deals = self.mt5.history_deals_get(start, end) or []
            return [self._deal(d) for d in deals]
        return await self.call(run)

    async def deals_by_position(self, position: int) -> list[dict]:
        return await self.call(lambda: [self._deal(d) for d in (self.mt5.history_deals_get(position=int(position)) or [])])

    async def modify_position(self, ticket: int, sl, tp) -> dict:
        def run():
            ps = self.mt5.positions_get(ticket=int(ticket))
            if not ps:
                return {"retcode": 10013, "comment": "Position not found"}
            req = {"action": self.mt5.TRADE_ACTION_SLTP, "position": int(ticket), "symbol": ps[0].symbol,
                   "sl": float(sl) if sl is not None else 0.0, "tp": float(tp) if tp is not None else 0.0,
                   "magic": ps[0].magic}
            return self._result(self.mt5.order_send(req))
        return await self.call(run)

    async def close_position(self, ticket: int, volume, tag: str, magic: int, deviation: int) -> dict:
        def run():
            ps = self.mt5.positions_get(ticket=int(ticket))
            if not ps:
                return {"retcode": 10013, "comment": "Position not found"}
            p = ps[0]
            side = "SELL" if p.type == self.mt5.POSITION_TYPE_BUY else "BUY"
            req = self._build({"symbol": p.symbol, "side": side, "volume": volume or p.volume, "tag": tag,
                               "magic": magic, "deviation": deviation, "position": p.ticket})
            out = self._result(self.mt5.order_send(req))
            out["position"] = p.ticket
            return out
        return await self.call(run)
