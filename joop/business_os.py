"""Business OS: every booking, request and order the AI takes becomes a deal in the company's Business OS.

Business OS is the CRM and business system that runs next to Joop AI (its own repository and server). This server's
Business OS address is a setting (BUSINESS_OS_URL): Joop never calls an address typed into the panel. The owner creates
an API key in Business OS («Настройки → Интеграции») and pastes it into «Каналы»; the key is checked with Business OS
before it is saved.

API facts this module relies on (Business OS docs/api.md):
- the key is sent as `Authorization: Bearer bos_…`;
- GET /api/v1/inbound/connection checks a key and names its company;
- POST /api/v1/inbound/events takes one lead, booking or order. It is idempotent by `eventId`: the same id again
  gets the deal already made (200 "duplicate"), so an answer lost on the way never makes a second deal.

The selection of what to send is shared with amoCRM (joop/crm.py: entries). Each item keeps the Business OS deal id in
`bos_id` ("-" when Business OS rejected the item as malformed), so nothing goes twice.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

import httpx
from sqlmodel import Session

from .crm import CHANNELS, Entry, entries
from .models import Business

log = logging.getLogger(__name__)

TYPES = {"booking": "booking.created", "lead": "lead.created", "order": "order.created"}


class BosError(Exception):
    def __init__(self, status: int, message: str = "") -> None:
        super().__init__(f"{status} {message}".strip())
        self.status, self.message = status, message


class BosClient:
    def __init__(self, http: httpx.Client, base: str, key: str) -> None:
        self.http, self.base, self._headers = http, base.rstrip("/"), {"Authorization": f"Bearer {key}"}

    def _call(self, method: str, path: str, body: Any = None) -> Any:
        try:
            r = self.http.request(method, f"{self.base}/api/v1/{path}", json=body, headers=self._headers, timeout=20.0)
        except httpx.HTTPError as exc:
            raise BosError(0, type(exc).__name__) from exc
        if r.status_code >= 400:
            try:
                detail = str(r.json().get("detail") or r.json().get("code") or "")[:200]
            except (ValueError, AttributeError):
                detail = ""
            raise BosError(r.status_code, detail)
        try:
            return r.json() if r.content else None
        except ValueError:
            return None

    def connection(self) -> dict:
        data = self._call("GET", "inbound/connection")
        return data if isinstance(data, dict) else {}

    def send(self, event: dict) -> str:
        data = self._call("POST", "inbound/events", event)
        deal_id = str((data or {}).get("dealId") or "") if isinstance(data, dict) else ""
        if not deal_id:
            raise BosError(200, "no deal id in the answer")
        return deal_id


def event(business: Business, entry: Entry) -> dict:
    """One inbound event. The id names this server's item, so a repeat delivery finds the deal already made."""
    contact: dict[str, Any] = {"name": (entry.customer or "Клиент").strip()[:200] or "Клиент"}
    if entry.phone:
        contact["phone"] = entry.phone[:40]
    payload: dict[str, Any] = {
        "eventId": f"{business.slug}:{entry.kind}:{entry.row.id}",
        "type": TYPES[entry.kind],
        "source": "joop",
        "contact": contact,
        "deal": {"title": entry.title[:200], "amount": entry.amount or None, "currency": "KGS"},
    }
    channel = CHANNELS.get(entry.channel, entry.channel)[:30]
    if channel:
        payload["channel"] = channel
    # Business OS shows the channel and the title on its own: the note keeps only what they do not say
    note = "\n".join(line for line in entry.note.split("\n") if line != entry.title and not line.startswith("Канал: "))
    if note:
        payload["note"] = note[:4000]
    return payload


def push_due(session: Session, client: BosClient, business: Business, now_utc: datetime, base: str = "") -> dict[str, int]:
    """Send new bookings, requests and orders as deals. Stops at the first error that is not about one item."""
    sent = skipped = 0
    for entry in entries(session, business, now_utc, base, marker="bos_id"):
        try:
            deal_id = client.send(event(business, entry))
        except BosError as exc:
            if exc.status in (400, 422):  # this item's data: skip it, keep going
                entry.row.bos_id = "-"
                session.add(entry.row)
                skipped += 1
                business.bos_error = f"Business OS не принял одну сделку ({exc.status} {exc.message})".strip()
                continue
            business.bos_error = ("Business OS не принимает ключ: создайте новый в «Настройки → Интеграции» и вставьте его в «Каналы»."
                                  if exc.status in (401, 403) else f"Business OS не ответил ({exc.status or 'нет связи'}). Повторим позже.")
            log.warning("Business OS push for %s stopped: %s", business.slug, exc)
            break
        entry.row.bos_id = deal_id
        session.add(entry.row)
        sent += 1
    else:
        if sent and not skipped:
            business.bos_error = ""  # all went through: an old problem is over
    if sent or skipped:
        business.bos_synced_at = now_utc
    session.add(business)
    return {"sent": sent, "skipped": skipped} if sent or skipped else {}
