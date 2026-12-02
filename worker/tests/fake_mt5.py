"""Minimal in-memory stand-in for the MetaTrader5 package (hedging account), for CI on Linux.

It mimics the call signatures and return shapes used by the bridge so the worker protocol,
type conversions and ticket semantics are tested without a Windows terminal.
"""
from __future__ import annotations

import itertools
import time
from collections import namedtuple
from datetime import datetime

ORDER_TYPE_BUY, ORDER_TYPE_SELL = 0, 1
POSITION_TYPE_BUY, POSITION_TYPE_SELL = 0, 1
DEAL_TYPE_BUY, DEAL_TYPE_SELL = 0, 1
DEAL_ENTRY_IN, DEAL_ENTRY_OUT = 0, 1
TRADE_ACTION_DEAL, TRADE_ACTION_SLTP = 1, 6
ORDER_TIME_GTC = 0
ORDER_FILLING_FOK, ORDER_FILLING_IOC, ORDER_FILLING_RETURN = 0, 1, 2
SYMBOL_TRADE_MODE_DISABLED, SYMBOL_TRADE_MODE_CLOSEONLY, SYMBOL_TRADE_MODE_FULL = 0, 3, 4
ACCOUNT_MARGIN_MODE_RETAIL_HEDGING = 2
ACCOUNT_TRADE_MODE_DEMO, ACCOUNT_TRADE_MODE_CONTEST, ACCOUNT_TRADE_MODE_REAL = 0, 1, 2

Account = namedtuple("Account", "login server currency balance credit equity profit margin margin_free margin_level "
                                "leverage trade_allowed margin_mode trade_mode")
Terminal = namedtuple("Terminal", "connected trade_allowed ping_last build")
Sym = namedtuple("Sym", "name digits point trade_tick_size trade_tick_value trade_contract_size volume_min volume_max "
                        "volume_step trade_stops_level trade_freeze_level currency_base currency_profit currency_margin "
                        "trade_mode filling_mode")
Tick = namedtuple("Tick", "bid ask time_msc")
Result = namedtuple("Result", "retcode comment volume price order deal request_id")
Check = namedtuple("Check", "retcode comment margin margin_free")
Pos = namedtuple("Pos", "ticket symbol type volume price_open price_current sl tp profit swap magic comment time")
Deal = namedtuple("Deal", "ticket order position_id symbol type entry volume price profit commission swap fee magic "
                          "comment time_msc reason")

S = {"init": False, "login": None, "balance": 10000.0, "positions": {}, "deals": [], "bid": 2650.00, "ask": 2650.25,
     "tickets": itertools.count(5000001)}
_GOLD = Sym("GOLD", 2, 0.01, 0.01, 1.0, 100.0, 0.01, 50.0, 0.01, 0, 0, "XAU", "USD", "USD", 4, 1)
_XAU = Sym("XAUUSD", 2, 0.01, 0.01, 1.0, 100.0, 0.01, 50.0, 0.01, 0, 0, "XAU", "USD", "USD", 4, 1)
SYMBOLS = {"GOLD": _GOLD, "XAUUSD": _XAU}


def initialize(**kw):
    if kw.get("password") != "good-pass":
        return False
    S["init"], S["login"] = True, kw["login"]
    return True


def shutdown():
    S["init"] = False


def last_error():
    return (1, "Success") if S["init"] else (-10004, "No IPC connection")


def terminal_info():
    return Terminal(True, True, 12000, 4410) if S["init"] else None


def _profit(p):
    cur = S["bid"] if p.type == 0 else S["ask"]
    d = (cur - p.price_open) if p.type == 0 else (p.price_open - cur)
    return round(d * 100 * p.volume, 2), cur


def account_info():
    if not S["init"]:
        return None
    fl = sum(_profit(p)[0] for p in S["positions"].values())
    margin = sum(p.volume * 100 * p.price_open / 100 for p in S["positions"].values())
    eq = S["balance"] + fl
    return Account(S["login"], "Fake-Server", "USD", S["balance"], 0.0, eq, fl, margin, eq - margin,
                   (eq / margin * 100) if margin else 0.0, 100, True, 2, ACCOUNT_TRADE_MODE_DEMO)


def symbol_select(sym, enable):
    return sym in SYMBOLS


def symbol_info(sym):
    return SYMBOLS.get(sym)


def symbol_info_tick(sym):
    return Tick(S["bid"], S["ask"], int(time.time() * 1000)) if sym in SYMBOLS else None


def order_calc_profit(t, sym, vol, o, c):
    return ((c - o) if t == 0 else (o - c)) * 100 * vol


def order_calc_margin(t, sym, vol, price):
    return vol * 100 * price / 100


def order_check(req):
    m = order_calc_margin(req["type"], req["symbol"], req["volume"], req["price"])
    ai = account_info()
    return Check(0 if ai.margin_free >= m else 10019, "Done", m, ai.margin_free - m)


def order_send(req):
    if req["action"] == TRADE_ACTION_SLTP:
        p = S["positions"].get(req["position"])
        if not p:
            return Result(10013, "Invalid request", 0, 0, 0, 0, 1)
        S["positions"][p.ticket] = p._replace(sl=req["sl"], tp=req["tp"])
        return Result(10009, "Request executed", 0, 0, 0, 0, 1)
    price = S["ask"] if req["type"] == 0 else S["bid"]
    now = int(time.time())
    if req.get("position"):
        p = S["positions"].pop(req["position"])
        profit, cur = _profit(p)
        did, oid = next(S["tickets"]), next(S["tickets"])
        S["deals"].append(Deal(did, oid, p.ticket, p.symbol, req["type"], 1, p.volume, cur, profit, -3.5 * p.volume,
                               0.0, 0.0, req["magic"], req["comment"], now * 1000, 3))
        S["balance"] += profit - 3.5 * p.volume
        return Result(10009, "Request executed", p.volume, cur, oid, did, 2)
    oid, did = next(S["tickets"]), next(S["tickets"])
    S["positions"][oid] = Pos(oid, req["symbol"], req["type"], req["volume"], price, price, req.get("sl", 0.0),
                              req.get("tp", 0.0), 0.0, 0.0, req["magic"], req["comment"], now)
    S["deals"].append(Deal(did, oid, oid, req["symbol"], req["type"], 0, req["volume"], price, 0.0,
                           -3.5 * req["volume"], 0.0, 0.0, req["magic"], req["comment"], now * 1000, 3))
    S["balance"] -= 3.5 * req["volume"]
    return Result(10009, "Request executed", req["volume"], price, oid, did, 3)


def positions_get(symbol=None, ticket=None):
    out = []
    for p in S["positions"].values():
        profit, cur = _profit(p)
        out.append(p._replace(profit=profit, price_current=cur))
    if symbol:
        out = [p for p in out if p.symbol == symbol]
    if ticket:
        out = [p for p in out if p.ticket == ticket]
    return tuple(out)


def history_deals_get(*args, ticket=None, position=None):
    if ticket:
        return tuple(d for d in S["deals"] if d.ticket == ticket)
    if position:
        return tuple(d for d in S["deals"] if d.position_id == position)
    start, end = args
    return tuple(d for d in S["deals"] if start.timestamp() * 1000 <= d.time_msc <= end.timestamp() * 1000 + 1)


def _datetime_unused(x: datetime):  # pragma: no cover
    return x
