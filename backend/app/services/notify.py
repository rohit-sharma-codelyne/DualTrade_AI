"""Notification center + optional outbound channels (Telegram, email, WhatsApp Business).

Messages never contain credentials. Outbound delivery is fire-and-forget so it never
blocks the execution path.
"""
from __future__ import annotations

import asyncio
import logging
import os
import smtplib
from email.message import EmailMessage

import httpx

from app.db import session_factory
from app.models import AuditLog, ExecutionLog, Notification, RiskEvent
from app.services.events import hub

log = logging.getLogger("dualtrade.notify")

_bg: set[asyncio.Task] = set()


def _spawn(coro) -> None:
    t = asyncio.create_task(coro)
    _bg.add(t)
    t.add_done_callback(_bg.discard)


async def _telegram(text: str) -> str:
    token, chat = os.getenv("DT_TELEGRAM_BOT_TOKEN"), os.getenv("DT_TELEGRAM_CHAT_ID")
    if not (token and chat):
        return "not_configured"
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post(f"https://api.telegram.org/bot{token}/sendMessage", json={"chat_id": chat, "text": text})
        return "sent" if r.status_code == 200 else f"error:{r.status_code}"
    except Exception as exc:  # noqa: BLE001
        return f"error:{type(exc).__name__}"


async def _whatsapp(text: str) -> str:
    token, phone_id, to = (os.getenv("DT_WHATSAPP_TOKEN"), os.getenv("DT_WHATSAPP_PHONE_ID"),
                           os.getenv("DT_WHATSAPP_TO"))
    if not (token and phone_id and to):
        return "not_configured"
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post(f"https://graph.facebook.com/v20.0/{phone_id}/messages",
                             headers={"Authorization": f"Bearer {token}"},
                             json={"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text}})
        return "sent" if r.status_code < 300 else f"error:{r.status_code}"
    except Exception as exc:  # noqa: BLE001
        return f"error:{type(exc).__name__}"


def _email_sync(subject: str, body: str, to: str | None = None) -> str:
    host, to = os.getenv("DT_SMTP_HOST"), to or os.getenv("DT_ALERT_EMAIL_TO")
    if not (host and to):
        return "not_configured"
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, os.getenv("DT_SMTP_FROM", "alerts@dualtrade.local"), to
    msg.set_content(body)
    try:
        with smtplib.SMTP(host, int(os.getenv("DT_SMTP_PORT", "587")), timeout=15) as s:
            s.starttls()
            if os.getenv("DT_SMTP_USER"):
                s.login(os.environ["DT_SMTP_USER"], os.environ.get("DT_SMTP_PASSWORD", ""))
            s.send_message(msg)
        return "sent"
    except Exception as exc:  # noqa: BLE001
        return f"error:{type(exc).__name__}"


async def send_email(subject: str, body: str, to: str) -> str:
    return await asyncio.to_thread(_email_sync, subject, body, to)


async def _deliver(nid: int, title: str, body: str, severity: str) -> None:
    text = f"[DualTrade {severity.upper()}] {title}\n{body}"
    results = await asyncio.gather(_telegram(text), _whatsapp(text) if severity == "critical" else asyncio.sleep(0, "skipped"),
                                   asyncio.to_thread(_email_sync, title, body) if severity != "info" else asyncio.sleep(0, "skipped"))
    async with session_factory()() as s:
        n = await s.get(Notification, nid)
        if n:
            n.delivery = {"telegram": results[0], "whatsapp": results[1], "email": results[2]}
            await s.commit()


async def notify(type_: str, title: str, body: str = "", severity: str = "info", user_id: int | None = None) -> None:
    async with session_factory()() as s:
        n = Notification(type=type_, title=title, body=body, severity=severity, user_id=user_id,
                         channels=["in_app", "browser", "telegram", "email", "whatsapp"])
        s.add(n)
        await s.commit()
        nid = n.id
    hub.publish("notification", {"id": nid, "type": type_, "title": title, "body": body, "severity": severity})
    _spawn(_deliver(nid, title, body, severity))


async def risk_event(type_: str, message: str, severity: str = "warning", account_id: int | None = None,
                     trade_group_id: int | None = None, data: dict | None = None) -> None:
    async with session_factory()() as s:
        s.add(RiskEvent(type=type_, severity=severity, message=message, account_id=account_id,
                        trade_group_id=trade_group_id, data=data))
        await s.commit()
    hub.publish("risk_event", {"type": type_, "message": message, "severity": severity, "trade_group_id": trade_group_id})


async def exec_log(event: str, message: str, trade_group_id: int | None = None, account_id: int | None = None,
                   level: str = "info", data: dict | None = None) -> None:
    async with session_factory()() as s:
        s.add(ExecutionLog(event=event, message=message, trade_group_id=trade_group_id, account_id=account_id,
                           level=level, data=data))
        await s.commit()
    log.log(logging.WARNING if level in ("warning", "error", "critical") else logging.INFO, "%s: %s", event, message)


async def audit(action: str, user_id: int | None, entity: str | None = None, entity_id: str | int | None = None,
                ip: str | None = None, data: dict | None = None) -> None:
    async with session_factory()() as s:
        s.add(AuditLog(action=action, user_id=user_id, entity=entity,
                       entity_id=None if entity_id is None else str(entity_id), ip=ip, data=data))
        await s.commit()
