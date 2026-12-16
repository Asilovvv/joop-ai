"""Example companies of a demo server (DEMO_COMPANIES).

A demo on a free PaaS instance (render.yaml) loses its database on every restart and every deploy: the founder console
opened empty, with no companies by sphere, no panel to open and no customer page to show. With DEMO_COMPANIES set, a
server that starts on a database without a single company makes the listed examples itself, one per sphere key (a key
named twice gives two companies of that sphere):

- the sphere's fictional example (joop/niches/<key>/demo.yaml), named «Демо …», login `demo-<key>`;
- shown to customers as the company's own (presets.showcase): the page /m/<login> has the price list, the chat
  /c/<login> answers with it, and the example's fictional address and phone are not kept;
- a trial, as after a sign-up, so the console shows them by sphere with a status;
- the panel and the app open with the login and DEMO_PASSWORD; without one every example gets a random password and
  opens only from the founder console («Открыть панель»).

The demo's Telegram bot (DEMO_TELEGRAM_TOKEN) is connected to one example at every start (connect_bot): the token and
the webhook's secret go with the database, so a bot connected in the panel answered only until the first restart.

A server that already has a company is left alone, so a restart makes nothing twice and a server with real customers
never gets examples. Examples count as companies on a trial in the console's numbers and are marked «пример» there.
Nobody signed them up, so they are left out of what the founder sells by: «Позвонить сегодня» (founder_calls), the
weekly line (founder_digest), retention and the pilot table. On a server that keeps its database they do not run
out either: their trial and their week of free times are renewed once a day (keep_fresh). This is for showing the
product: do not set DEMO_COMPANIES on a server real businesses sign up on.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
from functools import lru_cache
from datetime import datetime, timedelta

from sqlalchemy import func
from sqlmodel import Session, select

from . import billing, telegram_setup
from .config import Settings
from .models import Business, Slot, Subscription
from .niches import all_packs, get_pack
from .presets import create_business, showcase
from .profile import load_profile, open_times
from .timeutil import local_now, parse_closed_dates, parse_days_off

log = logging.getLogger(__name__)

SOURCE = "example"  # Subscription.source of an example: how the console and the call list tell it from a sign-up
MAX = 30  # companies one list may make: each is a price list, a week of free times and a password hash at start
MIN_PASSWORD = 8  # as a sign-up asks (joop/signup.py)
SITE_DEMO = "site-demo-"  # the live demo of the public site (joop/web/demo.py) is not a company


def wanted(text: str) -> list[str]:
    """The sphere keys of DEMO_COMPANIES, in order, repeats kept; a word that is not a sphere is skipped."""
    packs = all_packs()
    keys = []
    for word in re.split(r"[,;\s]+", text.strip().lower()):
        if not word:
            continue
        if word not in packs:
            log.warning("DEMO_COMPANIES: «%s» is not a sphere (joop/niches), skipped", word)
            continue
        keys.append(word)
    return keys[:MAX]


def is_example(sub: Subscription | None) -> bool:
    return sub is not None and sub.source == SOURCE


def count(session: Session) -> int:
    return session.exec(select(func.count()).select_from(Subscription).where(Subscription.source == SOURCE)).one()


def ids(session: Session) -> set[int]:
    """The example companies: what the founder's sales numbers leave out."""
    return set(session.exec(select(Subscription.business_id).where(Subscription.source == SOURCE)).all())


def _name(key: str, n: int) -> str:
    name = str(load_profile(get_pack(key).demo_file).get("name") or get_pack(key).label).strip()
    if "демо" not in name.lower():
        name = f"Демо {name}"  # whoever reads the name, on the page or in the console, sees it is not a real company
    return name if n == 1 else f"{name} {n}"


def seed(session: Session, settings: Settings, now: datetime) -> list[Business]:
    """Make the examples DEMO_COMPANIES lists, when the database has no company yet. Commits; returns what it made."""
    keys = wanted(settings.demo_companies)
    if not keys:
        return []
    if session.exec(select(Business.id).where(Business.slug.not_like(f"{SITE_DEMO}%"))).first() is not None:
        return []
    shared = settings.demo_password if len(settings.demo_password) >= MIN_PASSWORD else ""
    if settings.demo_password and not shared:
        log.warning("DEMO_PASSWORD is shorter than %d characters and is not used", MIN_PASSWORD)
    made: list[Business] = []
    seen: dict[str, int] = {}
    for key in keys:
        seen[key] = n = seen.get(key, 0) + 1
        slug = f"demo-{key.replace('_', '-')}" + ("" if n == 1 else f"-{n}")
        business = create_business(session, slug=slug, name=_name(key, n), password=shared or secrets.token_urlsafe(24),
                                   niche=key, demo=True, now_utc=now)
        showcase(session, business)
        billing.start_trial(session, business, settings.trial_days, now, SOURCE)
        made.append(business)
    session.commit()
    log.info("Demo server: made %d example companies (%s)", len(made), ", ".join(b.slug for b in made))
    return made


# --- a server that keeps its database -------------------------------------------------------------------------

DAY = timedelta(days=1)


@lru_cache(maxsize=None)
def _plan(niche: str) -> dict | None:
    """The sphere's example's free-times plan, read once per process (keep_fresh runs on every scheduler round)."""
    pack = get_pack(niche)
    plan = load_profile(pack.demo_file).get("slots") if pack.has("booking") else None
    return plan if isinstance(plan, dict) else None


def keep_fresh(session: Session, settings: Settings, now: datetime) -> int:
    """Examples do not run out. They were given a trial and a week of free times once; on a server that keeps its
    database nothing could be booked after a week, and after the trial the AI stopped answering their customers.
    Called at every start and on every round of the scheduler; the work itself is done once a day: an example still
    on its trial gets the whole trial again, and one whose last free time is nearer than its plan reaches gets the
    days that have come (profile.open_times skips what exists). An example the founder marked paid or paused is left
    as the founder made it. Commits; returns how many examples there are."""
    examples = _examples(session)
    for business in examples:
        sub = billing.get_subscription(session, business.id)
        ends = now + timedelta(days=settings.trial_days)
        if sub is not None and sub.status == "trial" and sub.paid_until is None and ends - sub.trial_ends_at >= DAY:
            sub.trial_ends_at = ends
            session.add(sub)
        plan = _plan(business.niche)
        if plan is not None:
            today = local_now(business.timezone, now).date()
            reach = today + timedelta(days=int(plan.get("days") or 7))
            off, closed = parse_days_off(business.days_off), parse_closed_dates(business.closed_dates)
            while reach > today and (reach.isoweekday() in off or reach in closed):
                reach -= timedelta(days=1)  # a day off has no times: the last working day is as far as they go
            latest = session.exec(select(func.max(Slot.start)).where(Slot.business_id == business.id)).one()
            if latest is None or latest.date() < reach:
                open_times(session, business, plan, now)
    session.commit()
    return len(examples)


# --- the demo's Telegram bot --------------------------------------------------------------------------------


def bot_secret(settings: Settings, slug: str) -> str:
    """The secret Telegram sends with every message of the demo bot (the webhook's secret_token). It depends only on
    the server's own secret (SESSION_SECRET, which render.yaml sets once) and the company's login, so a database made
    anew gets the same one: what Telegram was told once stays right, and a message it was already carrying while
    the server woke up is accepted."""
    return hmac.new(settings.session_secret.encode(), f"demo-telegram-bot:{slug}".encode(), hashlib.sha256).hexdigest()


def _examples(session: Session) -> list[Business]:
    return list(session.exec(select(Business).join(Subscription, Subscription.business_id == Business.id)
                             .where(Subscription.source == SOURCE).order_by(Business.id)).all())


def connect_bot(session: Session, rt, settings: Settings) -> str:
    """Connect the demo's Telegram bot (DEMO_TELEGRAM_TOKEN) to an example company: the one DEMO_TELEGRAM_COMPANY
    names by its login, or the first example. Called at every start: on a database made anew the bot is connected
    again, on a kept one Telegram is told this server's address once more. Only an example ever gets this bot: a real
    company's owner connects their own in the panel. The token is checked with Telegram before it is saved
    (telegram_setup.connect). Returns the bot's username when it is connected, "" when it is not (the log says why)."""
    token = settings.demo_telegram_token
    if not token:
        return ""
    examples = _examples(session)
    login = settings.demo_telegram_company.strip().lower()
    target = next((b for b in examples if b.slug == login), None) if login else (examples[0] if examples else None)
    if target is None:
        log.warning("DEMO_TELEGRAM_TOKEN: %s, the demo bot is not connected",
                    f"no example company has the login «{login}»" if login else "this server has no example companies")
        return ""
    if not telegram_setup.TOKEN.fullmatch(token):
        log.warning("DEMO_TELEGRAM_TOKEN does not look like a bot token (copy it whole from @BotFather), the demo bot is not connected")
        return ""
    moved = [(b, b.telegram_bot_username) for b in examples if b.id != target.id and b.telegram_bot_token == token]
    for other, _ in moved:  # the bot answered for another example before DEMO_TELEGRAM_COMPANY was changed
        other.telegram_bot_token = other.telegram_bot_username = ""
        session.add(other)
    # A database that already has this bot on this example keeps the secret Telegram was given for it. Anywhere
    # else (a database made anew, an example with no bot or with another one) the example gets the lasting secret.
    kept_secret = target.telegram_secret
    if target.telegram_bot_token != token:
        target.telegram_secret = bot_secret(settings, target.slug)
        session.add(target)
    session.commit()  # before Telegram is asked: the database is not held while a network call is under way
    result = telegram_setup.connect(session, rt, settings, target, token)
    problems = [text for text, kind in result.notes if kind == "error"]
    if not result.ok:
        # Nothing may be left half-changed: a bot the example had before (connected in its panel) still gets its
        # messages under the old secret, and the example the demo bot answered for keeps it until a start succeeds.
        target.telegram_secret = kept_secret
        session.add(target)
        for other, username in moved:
            other.telegram_bot_token, other.telegram_bot_username = token, username
            session.add(other)
        session.commit()
        log.warning("DEMO_TELEGRAM_TOKEN: the demo bot is not connected to %s: %s", target.slug, " ".join(problems))
        return ""
    if problems:
        log.warning("Demo bot @%s for %s: %s", result.username, target.slug, " ".join(problems))
    else:
        log.info("Demo bot @%s answers for %s", result.username, target.slug)
    return result.username

