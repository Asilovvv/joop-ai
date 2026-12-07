"""A new business signs itself up: on the site (/signup, joop/web/saas.py) or in the app (/api/mobile/signup).

One way for both, so a business made in the app is the one made on the site: the niche's sample price list and hours
(flagged as an example until changed: samples.py), no fake address, phone or terms that would reach real customers,
a trial, the referring partner.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import threading
from datetime import datetime

from sqlmodel import Session

from . import billing, partners
from .models import Business
from .niches import all_packs
from .presets import SlugTaken, create_business

log = logging.getLogger(__name__)


class Refused(Exception):
    """The sign-up cannot be made; the message is for the person signing up."""


SIGNUPS_PER_HOUR = 3  # from one address: a real owner signs up once; a script is stopped here
TOO_MANY = "С этого адреса уже зарегистрировали несколько компаний. Попробуйте через час."
_signups: dict[str, list[float]] = {}  # address -> times of sign-ups this hour; reset with the process
_signups_lock = threading.Lock()  # requests run on a thread pool: the check and the reservation are one step


SIGNUP_ADDRESSES = 20_000  # how many addresses are remembered: a flood of new ones must not fill the memory


def _bucket(address: str) -> str:
    """Whom the limit counts: an IPv4 address, or the /64 network of an IPv6 one. A provider gives a home or a
    phone a whole /64, so one script can write from billions of its addresses."""
    try:
        ip = ipaddress.ip_address(address.strip())
    except ValueError:
        return address
    return str(ipaddress.ip_network(f"{ip}/64", strict=False).network_address) if ip.version == 6 else str(ip)


def reserve(address: str, now: float) -> bool:
    """Take one of the address's sign-ups for this hour, on the site and in the app together; False when none is
    left. Kept on the server: a limit kept in the visitor's cookie is gone with the cookie (security review F5).
    Reserved before the slow part, so parallel requests cannot all pass the check."""
    key = _bucket(address)
    with _signups_lock:
        recent = [t for t in _signups.get(key, []) if now - t < 3600]
        if len(recent) >= SIGNUPS_PER_HOUR:
            return False
        if key not in _signups and len(_signups) >= SIGNUP_ADDRESSES:  # forget what the hour has already freed
            for old in [k for k, times in _signups.items() if not any(now - t < 3600 for t in times)]:
                del _signups[old]
            if len(_signups) >= SIGNUP_ADDRESSES:
                return False  # that many addresses signing up within one hour is the flood itself
        _signups[key] = recent + [now]
        return True


def give_back(address: str, now: float) -> None:
    """A refused form is not a sign-up: return the place `reserve` took."""
    key = _bucket(address)
    with _signups_lock:
        if now in _signups.get(key, []):
            _signups[key].remove(now)
            if not _signups[key]:
                del _signups[key]


def register(session: Session, *, slug: str, name: str, niche: str, phone: str, password: str, trial_days: int,
             now: datetime, contact_name: str = "", source: str = "signup", ref: str = "") -> Business:
    """Create the business with its trial; the caller commits. `slug` comes from saas.unique_slug."""
    name, phone = name.strip()[:120], phone.strip()[:40]
    if len(name) < 2 or len(password) < 8 or len(re.sub(r"\D", "", phone)) < 9:
        raise Refused("Укажите название, телефон и пароль не короче 8 символов.")
    if niche not in all_packs():
        niche = "other"
    try:
        business = create_business(session, slug=slug, name=name, password=password, niche=niche, demo=True, now_utc=now)
    except SlugTaken:
        raise Refused("Не получилось создать компанию, попробуйте ещё раз.") from None
    # The demo profile brings a sample price list and hours (flagged until changed: samples.hours_are_example); its
    # address, phone and terms are fake and would reach real customers as fact, so they start empty.
    business.address = ""
    business.phone = phone
    business.description = business.booking_policy = ""
    business.min_order = business.delivery_fee = business.free_delivery_from = 0
    billing.start_trial(session, business, trial_days, now, source, contact_name.strip()[:120], phone)
    partner = partners.find_active(session, ref)
    if partner is not None:
        partners.attach(session, business.id, partner)
    session.add(business)
    log.info("New sign-up: %s (%s, %s)", business.slug, niche, source)
    return business
