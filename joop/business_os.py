"""Business OS: every booking, request and order the AI takes becomes a deal in the company's Business OS.

Business OS is the CRM and business system that runs next to Joop AI (its own repository and server). This server's
Business OS address is a setting (BUSINESS_OS_URL): Joop never calls an address typed into the panel. The owner creates
an API key in Business OS («Настройки → Интеграции») and pastes it into «Каналы»; the key is checked with Business OS
before it is saved.

API facts this module relies on (Business OS docs/api.md):
- the key is sent as `Authorization: Bearer bos_…`;
- GET /api/v1/inbound/connection checks a key and names its company;
- POST /api/v1/inbound/events takes one lead, booking or order. It is idempotent by `eventId`: the same id again
  gets the deal already made (200 "duplicate"), so an answer lost on the way never makes a second deal;
- lengths are counted in UTF-16 units (Java), so an emoji counts twice; text with U+0000 is refused
  (400 invalid_characters), since PostgreSQL cannot store it.

The selection of what to send is shared with amoCRM (joop/crm.py: entries). Each item keeps the Business OS deal id in
`bos_id` ("-" when Business OS refused the item for its own data), so nothing goes twice.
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
REFUSED = (400, 409, 422)  # the item's own data: it will never go, so it is marked and skipped
DOWN_AFTER = 3  # server errors in a row: Business OS is down, the rest waits for the next round


def fit(text: str, units: int) -> str:
    """The text without U+0000 and cut to `units` UTF-16 units, the way Business OS counts, never half a character."""
    text, used = text.replace("\x00", ""), 0
    for i, ch in enumerate(text):
        used += 2 if ord(ch) > 0xFFFF else 1
        if used > units:
            return text[:i]
    return text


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


def event_id(business: Business, entry: Entry) -> str:
    """This server's item and the moment it was made. A repeat delivery of the item finds the deal already made; a
    database restored from a backup gives the next item an old number again, and its own moment keeps it a new deal."""
    made = entry.row.created_at.strftime("%Y%m%d%H%M%S%f") if entry.row.created_at else "0"
    return f"{business.slug[:100]}:{entry.kind}:{entry.row.id}:{made}"


def event(business: Business, entry: Entry) -> dict:
    """One inbound event, every text within Business OS's limits."""
    contact: dict[str, Any] = {"name": fit((entry.customer or "").strip(), 200).strip() or "Клиент"}
    if phone := fit(entry.phone or "", 40):
        contact["phone"] = phone
    payload: dict[str, Any] = {
        "eventId": event_id(business, entry),
        "type": TYPES[entry.kind],
        "source": "joop",
        "contact": contact,
        "deal": {"title": fit(entry.title, 200), "amount": entry.amount or None, "currency": "KGS"},
    }
    channel = fit(CHANNELS.get(entry.channel, entry.channel), 30)
    if channel:
        payload["channel"] = channel
    # Business OS shows the channel and the title on its own: the note keeps only what they do not say
    note = "\n".join(line for line in entry.note.split("\n") if line != entry.title and not line.startswith("Канал: "))
    if note := fit(note, 4000):
        payload["note"] = note
    return payload


def push_due(session: Session, client: BosClient, business: Business, now_utc: datetime, base: str = "") -> dict[str, int]:
    """Send new bookings, requests and orders as deals. One item never holds up the rest: an item refused for its own
    data is marked and skipped, a server error on one item leaves it for the next round. The round stops when the key,
    the address or the connection is wrong, or after a few server errors in a row (Business OS is down)."""
    sent = skipped = failed = in_a_row = 0
    for entry in entries(session, business, now_utc, base, marker="bos_id"):
        try:
            deal_id = client.send(event(business, entry))
        except BosError as exc:
            if exc.status in REFUSED:  # Business OS is up and answered about this item
                entry.row.bos_id = "-"
                session.add(entry.row)
                skipped, in_a_row = skipped + 1, 0
                business.bos_error = f"Business OS не принял одну сделку ({exc.status} {exc.message})".strip()
                continue
            business.bos_error = ("Business OS не принимает ключ: создайте новый в «Настройки → Интеграции» и вставьте его в «Каналы»."
                                  if exc.status in (401, 403) else f"Business OS не ответил ({exc.status or 'нет связи'}). Повторим позже.")
            failed, in_a_row = failed + 1, in_a_row + 1
            if exc.status >= 500 and in_a_row < DOWN_AFTER:
                continue  # this item waits for the next round, the others go now
            log.warning("Business OS push for %s stopped: %s", business.slug, exc)
            break
        in_a_row = 0
        entry.row.bos_id = deal_id
        session.add(entry.row)
        sent += 1
    else:
        if sent and not skipped and not failed:
            business.bos_error = ""  # all went through: an old problem is over
    if sent or skipped:
        business.bos_synced_at = now_utc
    session.add(business)
    return {"sent": sent, "skipped": skipped} if sent or skipped else {}
