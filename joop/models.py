"""Database tables.

Times: ``*_at`` columns are naive UTC; ``Slot.start`` and ``Booking.start`` are naive local
time of the business. Every row belongs to one business (multi-tenant from day one).
"""

from __future__ import annotations

from datetime import date as date_type
from typing import Optional

from pydantic import NaiveDatetime
from sqlalchemy import UniqueConstraint
from sqlmodel import Field, SQLModel

from .crypto import EncryptedString
from .timeutil import utcnow


class Business(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    slug: str = Field(index=True, unique=True)
    name: str
    niche: str = "dental"
    description: str = ""
    tone: str = ""
    booking_policy: str = ""
    address: str = ""
    phone: str = ""
    hours_text: str = ""
    work_start: str = "09:00"
    work_end: str = "19:00"
    days_off: str = "7"  # ISO weekdays, comma separated: 1 = Monday ... 7 = Sunday
    closed_dates: str = ""  # whole days closed besides days_off (holidays, a vacation): ISO dates, comma separated
    holiday_hinted: str = ""  # the break (its first date, ISO) the morning digest already asked to close (joop/holidays.py)
    timezone: str = "Asia/Bishkek"
    extra_rules: str = ""
    greeting: str = ""
    bot_enabled: bool = True
    reminder_hour: int = 18
    digest_hour: int = 8
    takeover_minutes: int = 720  # after a staff reply the AI stays out of that chat this long (joop/agent/engine.py)
    self_service: bool = True  # the AI cancels and moves a customer's own booking on request (joop/selfservice.py)
    # Orders (cafes, wholesale), in som. 0 = not set.
    min_order: int = 0
    delivery_fee: int = 0
    free_delivery_from: int = 0

    admin_password_hash: str = ""
    admin_link_code: str = ""
    admin_chat_ids: str = ""  # Telegram chat ids that receive notifications, comma separated
    admin_bot: str = ""  # the bot those chats were linked through (channels.telegram.bot_id); "" = linked before 0063

    telegram_bot_token: str = Field(default="", sa_type=EncryptedString)  # encrypted at rest (joop/crypto.py)
    telegram_secret: str = ""
    telegram_bot_username: str = ""  # from getMe when the bot is connected: for t.me links on the counter card
    telegram_business_connection: str = ""  # the owner's personal Telegram (Telegram Business), approved in joop/tgbusiness.py
    test_link_code: str = ""  # t.me/<bot>?start=test_<code> marks the owner's own chat as a test; secret, so customers cannot
    example_niche: str = ""  # the niche whose sign-up example the business got (joop/samples.py); a later niche change keeps it
    ig_comments: bool = False  # answer questions left as comments under posts in Direct (joop/ig_comments.py)
    ig_comment_keywords: str = ""  # comma-separated; empty = the default list
    ig_comment_public_reply: str = "Ответили вам в Директ"  # the public pointer under the comment; empty = none
    ig_username: str = ""  # the business's own Instagram username (from /me): its own comments are not questions
    wa_phone_number_id: str = Field(default="", index=True)
    wa_access_token: str = Field(default="", sa_type=EncryptedString)  # encrypted at rest (joop/crypto.py)
    wa_reminder_template: str = ""
    wa_template_lang: str = "ru"
    wa_missed_call_template: str = ""  # approved WhatsApp template for «мы пропустили ваш звонок», {{1}} = name (joop/missed_calls.py)
    missed_call_token: str = ""  # secret of /webhooks/missed-call/<slug>; empty = missed calls are not taken
    ig_account_id: str = Field(default="", index=True)
    ig_access_token: str = Field(default="", sa_type=EncryptedString)  # encrypted at rest (joop/crypto.py)
    altegio_location_id: int = 0  # Altegio location the schedule lives in; 0 = not connected (joop/altegio.py)
    altegio_token: str = Field(default="", sa_type=EncryptedString)  # the salon's own partner token, optional; encrypted
    altegio_synced_at: Optional[NaiveDatetime] = None
    altegio_error: str = ""  # last sync problem, shown in the panel
    crm_domain: str = ""  # amoCRM / Kommo account address, e.g. mycompany.amocrm.ru (joop/crm.py); "" = off
    crm_token: str = Field(default="", sa_type=EncryptedString)  # long-lived token of a private integration; encrypted
    crm_pipeline_id: int = 0  # 0 = the account's main pipeline
    crm_synced_at: Optional[NaiveDatetime] = None
    crm_error: str = ""
    bos_key: str = Field(default="", sa_type=EncryptedString)  # Business OS API key (joop/business_os.py); encrypted
    bos_company: str = ""  # the Business OS company the key belongs to, as Business OS named it when connecting
    bos_synced_at: Optional[NaiveDatetime] = None
    bos_error: str = ""
    # Joop's own API and webhooks (joop/api.py): off until the owner makes a key or saves an address
    api_key_hash: str = Field(default="", index=True)  # sha256 of the key; the key itself is shown once
    api_key_hint: str = ""  # its last four characters, to tell keys apart
    api_booking: bool = False  # the key may also book free times (POST /api/v1/bookings): off until the owner turns it on
    webhook_url: str = ""
    webhook_secret: str = Field(default="", sa_type=EncryptedString)  # HMAC key the receiver checks signatures with
    webhook_since: Optional[NaiveDatetime] = None  # events from this moment on; nothing older is sent
    webhook_error: str = ""
    ig_token_refreshed_at: Optional[NaiveDatetime] = None

    # After-visit follow-ups (joop/followups.py): ask for a rating, invite back when it is time again
    review_requests: bool = False
    review_url: str = ""  # 2GIS / Google Maps page where happy customers leave a review
    return_invites: bool = False
    intake_questions: str = ""  # asked right after a booking, one per line (joop/intake.py)
    loyalty_every: int = 0  # every N-th visit gets loyalty_reward (0 = off)
    loyalty_reward: str = ""
    deposit_amount: int = 0  # prepayment in som asked after an AI booking (joop/deposits.py); 0 = off
    deposit_details: str = ""  # how to pay: transfer by phone number, a payment link
    deposit_hours: int = 2  # hours the customer has to pay
    deposit_auto_cancel: bool = False  # release the booking when nothing came by the deadline
    nudge_unfinished: bool = False  # follow up once with two free times when a customer asked and went quiet (joop/unfinished.py)
    release_unconfirmed_hours: int = 0  # free a reminded, unconfirmed booking this many hours before the visit; 0 = off
    lead_nudge_minutes: int = 30  # remind staff about a request nobody answered (joop/nudges.py); 0 = off
    first_week_report_at: Optional[NaiveDatetime] = None  # the day-7 report went out (scheduler.first_week_report_text)
    example_ok: bool = False  # the owner confirmed that rows still equal to the sign-up example are real (joop/samples.py)

    # Public menu / price list /m/<slug> with QR codes (joop/web/menu.py)
    menu_enabled: bool = False
    menu_chat_url: str = ""  # where "Заказать" leads: t.me / wa.me / instagram link
    page_booking: bool = False  # customers book a free time themselves on /m/<slug>/book, no chat (joop/page_booking.py)

    last_reminder_date: str = ""
    last_digest_date: str = ""
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class Service(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    name: str
    name_ky: str = ""  # Kyrgyz name, so the model does not translate service names on the fly
    price: str = ""  # free text, e.g. "от 3 500"
    price_value: Optional[int] = None  # exact price in som when the text is a single number; used for order totals
    note: str = ""
    category: str = ""
    available: bool = True  # False = stop list / sold out: the AI does not offer it
    sort: int = 0
    repeat_days: int = 0  # invite the customer back this many days after the visit (0 = never)
    external_id: str = ""  # id in the booking system the price list comes from (Altegio)
    upsell_id: int = 0  # another service offered right after a booking for this one (joop/upsell.py); 0 = none
    stock: Optional[int] = None  # pieces on the shelf; None = not tracked (joop/stock.py)
    stock_min: int = 0  # tell the staff when the stock falls to this
    sold_out: bool = False  # taken off sale by the stock reaching zero (not by the owner's stop list)


class Staff(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    name: str
    role: str = ""
    handles: str = ""  # what this person takes care of, used to pick the right specialist
    capacity: int = 0  # seats for a table, 0 = not relevant
    group_size: int = 0  # group class: how many people one slot takes (0 or 1 = one booking per slot)
    active: bool = True
    external_id: str = ""  # id in the booking system the schedule comes from (Altegio)
    altegio_times_at: Optional[NaiveDatetime] = None  # free times last read from Altegio (UTC): oldest are read first


class Faq(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    question: str
    question_ky: str = ""  # the same question in Kyrgyz: helps the AI match Kyrgyz customers' wording
    answer: str
    source_lead_id: Optional[int] = None  # the handoff this entry answers (joop/faq_gaps.py), so it leaves the list


class Slot(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    staff_id: int = Field(foreign_key="staff.id", index=True)
    start: NaiveDatetime = Field(index=True)
    duration_min: int = 60
    status: str = "free"  # free | booked (full, or marked busy by staff) | closed (staff closed it: joop/schedule.py)
    seats: int = 1  # bookings this slot takes: 1, or the group size for group classes
    taken: int = 0  # seats already booked


class Conversation(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("business_id", "channel", "chat_id"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    channel: str  # telegram | whatsapp | instagram
    chat_id: str
    display_name: str = ""
    customer_name: str = ""
    customer_phone: str = ""
    # the chat's own number, vouched for by the channel (Telegram's «share my contact»): what the customer types into
    # customer_phone can be anybody's, this cannot (memberships.trusted_phone)
    verified_phone: str = ""
    ai_paused_until: Optional[NaiveDatetime] = None
    last_customer_at: Optional[NaiveDatetime] = None
    last_message_at: NaiveDatetime = Field(default_factory=utcnow)
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    broadcast_opt_out: bool = False  # the customer answered "стоп" to a broadcast (joop/broadcasts.py)
    reviewed_at: Optional[NaiveDatetime] = None  # a person first opened this dialogue in the panel (joop/retention.py)
    ai_checked_at: Optional[NaiveDatetime] = None  # the owner read it in «Разбор недели» (joop/weekly_review.py)
    followup_at: Optional[NaiveDatetime] = None  # the one follow-up to a customer who asked and went quiet (joop/unfinished.py)
    invited_at: Optional[NaiveDatetime] = None  # last invitation into an empty slot sent from «Пустые окна» (joop/gaps.py)
    # the business last wrote first with what the customer did not ask for and may refuse: a rating request, an invitation,
    # the one follow-up, «снова в наличии». A bare «стоп» as their next word unsubscribes (joop/broadcasts.py: opt_change)
    unasked_at: Optional[NaiveDatetime] = None
    blocked_at: Optional[NaiveDatetime] = None  # staff put this chat on the block list: no AI, no staff notes, nothing Joop starts (followups.deliver_to_chat)
    blocked_by: str = ""
    # the owner or staff wrote to their own bot (from the alerts chat, or via the panel's «Написать боту» link):
    # answered like a customer, but counted nowhere, like the panel's test chat (joop/stats.py)
    staff_test: bool = False

    @property
    def silenced(self) -> bool:
        """Nothing Joop starts goes to this chat: the customer said «стоп», or staff blocked it."""
        return self.broadcast_opt_out or self.blocked_at is not None


TAKEOVER_CHOICES = {15: "15 минут", 60: "1 час", 180: "3 часа", 720: "12 часов", 1440: "24 часа"}


def takeover_words(minutes: int) -> str:
    return TAKEOVER_CHOICES.get(minutes) or f"{minutes} мин"


class Message(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    conversation_id: int = Field(foreign_key="conversation.id", index=True)
    role: str  # customer | ai | staff
    text: str
    created_at: NaiveDatetime = Field(default_factory=utcnow, index=True)
    off_hours: bool = False
    external_id: str = Field(default="", index=True)
    # A customer's photo, video, file or voice message: where its channel keeps it (Telegram file_id, WhatsApp media id,
    # Instagram URL). Staff open it from the panel (joop/web/media.py); Joop stores no copy.
    media_ref: str = ""
    author: str = ""  # who of the staff wrote it, for replies sent from the panel
    # Claude usage for AI replies (thinking tokens count as output)
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    language_fixed: bool = False
    # An AI reply to a Kyrgyz message: ky (in Kyrgyz, as written or rewritten), untranslated (the rewrite failed),
    # numbers (the rewrite changed a time, date or sum: the Russian draft was sent). Empty for other messages.
    kyrgyz: str = ""


class Booking(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    slot_id: Optional[int] = Field(default=None, foreign_key="slot.id")
    conversation_id: Optional[int] = Field(default=None, foreign_key="conversation.id", index=True)
    staff_id: Optional[int] = Field(default=None, foreign_key="staff.id")
    staff_name: str = ""
    start: NaiveDatetime = Field(index=True)
    service: str = ""
    party_size: int = 0
    customer_name: str = ""
    customer_phone: str = ""
    channel: str = ""
    chat_id: str = ""
    status: str = "booked"  # booked | cancelled
    source: str = "ai"
    # booked on the public page from a browser logged in to the panel (a caller booked by staff, the owner's try): a real
    # booking everywhere, only not a customer booking by themselves for «Первый настоящий клиент» (joop/web/saas.py)
    by_staff: bool = False
    external_id: str = ""  # record id in the salon's booking system (Altegio), when the booking went there too
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    created_off_hours: bool = False
    reminder_status: str = ""  # "" | sent | manual | failed
    confirmed_at: Optional[NaiveDatetime] = None  # the customer answered "да" to the reminder (joop/confirm.py)
    review_status: str = ""  # "" | asked | rated | skipped
    review_asked_at: Optional[NaiveDatetime] = None
    rating: Optional[int] = None  # 1-5 from the customer after the visit
    return_status: str = ""  # "" | sent | manual | off (the customer said «стоп»): invitation to come again
    return_sent_at: Optional[NaiveDatetime] = None  # when it went out: one invitation, then two weeks of quiet (followups.QUIET_DAYS)
    intake_status: str = ""  # "" | asked | answered
    intake_answers: str = ""
    loyalty_visit: int = 0  # this was the customer's N-th visit and earned the reward
    deposit_due: int = 0  # prepayment asked, som (joop/deposits.py)
    deposit_status: str = ""  # "" | awaiting | check | paid | overdue | expired
    deposit_deadline: Optional[NaiveDatetime] = None  # UTC
    crm_id: str = ""  # deal id in amoCRM ("-" = the CRM rejected it), joop/crm.py
    bos_id: str = ""  # deal id in Business OS ("-" = it rejected the item), joop/business_os.py
    upsell_status: str = ""  # "" | offered | accepted | declined (joop/upsell.py)
    upsell_service: str = ""
    upsell_price: int = 0
    paid_som: int = 0  # what the customer paid after the visit, recorded by staff (joop/cash.py); 0 = not recorded
    paid_method: str = ""  # cash | card | transfer
    paid_at: Optional[NaiveDatetime] = None
    receipt_at: Optional[NaiveDatetime] = None  # staff marked that the fiscal receipt was printed on the business's own ККМ


class Lead(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    conversation_id: Optional[int] = Field(default=None, foreign_key="conversation.id")
    # handoff | request (booking without a slot) | lead (qualified) | media | error | limit (the AI stopped in a chat that
    # made it answer too often, joop/agent/engine.py)
    kind: str = "handoff"
    summary: str = ""
    details: str = ""  # qualification answers for kind="lead", e.g. "Бюджет: 60 000 $; Район: Джал"
    customer_name: str = ""
    customer_phone: str = ""
    channel: str = ""
    chat_id: str = ""
    status: str = "new"  # new | done
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    off_hours: bool = False
    nudged_at: Optional[NaiveDatetime] = None  # staff were reminded that nobody answered (joop/nudges.py)
    closed_by: str = ""  # who marked it done
    stage: str = "new"  # sales funnel: new | contacted | booked | visited | lost (joop/funnel.py)
    crm_id: str = ""  # deal id in amoCRM ("-" = the CRM rejected it), joop/crm.py
    bos_id: str = ""  # deal id in Business OS ("-" = it rejected the item), joop/business_os.py


class Order(SQLModel, table=True):
    """A cart the AI collected (cafe, wholesale). Totals are computed by code from catalog prices."""

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    conversation_id: Optional[int] = Field(default=None, foreign_key="conversation.id")
    customer_name: str = ""
    customer_phone: str = ""
    mode: str = "pickup"  # pickup | delivery
    address: str = ""
    wanted_time: str = ""
    comment: str = ""
    total: Optional[int] = None  # items + delivery; None when some price is not exact ("от ...")
    delivery_fee: int = 0
    status: str = "new"  # new | accepted | sent | done | cancelled (joop/order_status.py)
    channel: str = ""
    chat_id: str = ""
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    created_off_hours: bool = False
    crm_id: str = ""  # deal id in amoCRM ("-" = the CRM rejected it), joop/crm.py
    bos_id: str = ""  # deal id in Business OS ("-" = it rejected the item), joop/business_os.py
    sent_at: Optional[NaiveDatetime] = None  # marked «В пути» / «Готов к выдаче»: an uncollected pickup counts from here
    reminded_at: Optional[NaiveDatetime] = None  # «пора повторить заказ?» tried after this order (joop/reorders.py)
    reminder_ok: bool = False  # ...and the channel took it: only then is a bare «стоп» an answer to it


class OrderLine(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    order_id: int = Field(foreign_key="order.id", index=True)
    item_id: Optional[int] = Field(default=None, foreign_key="service.id")
    name: str
    quantity: int = 1
    unit_price: Optional[int] = None
    note: str = ""


# --- SaaS: self-serve sign-up, billing and the founder's sales pipeline --------------------------


class Subscription(SQLModel, table=True):
    """One per business that signed up by itself or was created from the owner console.
    A business without a row (created from the command line) is never blocked."""

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", unique=True, index=True)
    status: str = "trial"  # trial | active | suspended
    plan: str = "pro"  # pro | free: one master, never expires, the AI signs its replies with Joop (free_plan.py)
    price_som: int = 0  # monthly price agreed with this business; 0 = the default price from settings
    trial_ends_at: Optional[NaiveDatetime] = None
    paid_until: Optional[NaiveDatetime] = None
    contact_name: str = ""
    contact_phone: str = ""
    source: str = "signup"  # signup | owner | prospect
    note: str = ""  # the founder's private note
    cancelled_at: Optional[NaiveDatetime] = None  # the owner cancelled: the AI works to the end of the paid period, no grace
    cancel_reason: str = ""
    year_offered_at: Optional[NaiveDatetime] = None  # the founder sent the year offer (joop/annual.py)
    end_told: str = ""  # "<end of the period>/<step>" last said to the owner about it (joop/period_end.py)
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class SignatureClick(SQLModel, table=True):
    """Someone followed the «отвечает Joop AI» line of a free business to Joop's site (joop/free_plan.py)."""

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class Customer(SQLModel, table=True):
    """What a person adds to a customer card the AI assembled: a note and tags (joop/customers.py)."""

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    key: str = Field(index=True)  # nine digits of the phone, or «channel:chat_id» for a chat without one
    note: str = ""
    tags: str = ""  # comma-separated
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class StockMove(SQLModel, table=True):
    """One change of a tracked item's stock: an order, a cancellation, a recount (joop/stock.py)."""

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    service_id: int = Field(foreign_key="service.id", index=True)
    delta: int
    left: int
    reason: str  # order | return | recount
    who: str = ""
    order_id: Optional[int] = Field(default=None, index=True)
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class ConversationNote(SQLModel, table=True):
    """A staff-only note in a dialogue: never sent to the customer and never part of what the AI reads.

    Kept apart from Message on purpose — the AI's history, broadcasts, audits and exports read Message.
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    conversation_id: int = Field(foreign_key="conversation.id", index=True)
    author: str = ""
    text: str
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class QuickReply(SQLModel, table=True):
    """A ready answer staff put into the reply box of a dialogue (joop/quick_replies.py)."""

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    title: str
    text: str
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class WebhookDelivery(SQLModel, table=True):
    """One event sent (or being retried) to the business's webhook address (joop/api.py)."""

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    kind: str  # booking.created | booking.paid | order.created | lead.created
    object_id: int
    attempts: int = 0
    delivered_at: Optional[NaiveDatetime] = None
    last_error: str = ""
    created_at: NaiveDatetime = Field(default_factory=utcnow, index=True)


class Payment(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    amount_som: int
    method: str = "manual"  # manual | freedompay
    status: str = "pending"  # pending | paid | failed
    period_days: int = 30
    provider_payment_id: str = Field(default="", index=True)
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    paid_at: Optional[NaiveDatetime] = None


class Prospect(SQLModel, table=True):
    """A business the founder wants to sell to. Not tenant data: only the owner console sees it."""

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    niche: str = "other"
    city: str = "Бишкек"
    contact_name: str = ""
    phone: str = ""
    instagram: str = ""
    notes: str = ""
    language: str = "ru"  # ru | ky: language of the first message
    status: str = "new"  # new | contacted | replied | demo | trial | paid | lost
    message: str = ""  # AI draft of the first message; the founder edits and sends it himself
    demo_business_id: Optional[int] = Field(default=None, foreign_key="business.id")
    next_step_at: Optional[NaiveDatetime] = None
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class Partner(SQLModel, table=True):
    """Someone who brings businesses (an SMM specialist, an agency) and earns a share of their payments."""

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    phone: str = ""
    code: str = Field(index=True, unique=True)  # public: goes into the sign-up link ?ref=code
    secret: str = Field(index=True, unique=True)  # private: the partner's own stats page /partner/<secret>
    percent: int = 20  # share of every payment by a referred business
    active: bool = True
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class Referral(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", unique=True, index=True)
    partner_id: int = Field(foreign_key="partner.id", index=True)
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class PartnerPayout(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    partner_id: int = Field(foreign_key="partner.id", index=True)
    amount_som: int
    note: str = ""
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class StudioRequest(SQLModel, table=True):
    """A business asks Joop Studio for a website, slides or a menu; AI drafts it, the founder checks and delivers."""

    id: Optional[int] = Field(default=None, primary_key=True)
    kind: str = "site"  # site | slides | menu | other
    business_name: str
    contact_name: str = ""
    phone: str = ""
    niche: str = "other"
    description: str = ""  # what the customer wrote: services, prices, address, wishes
    status: str = "new"  # new | draft | sent | paid | done | lost
    price_som: int = 0
    content_json: str = ""  # AI draft of the site's text, as JSON; rendered by our own template
    public_slug: Optional[str] = Field(default=None, index=True, unique=True)
    published: bool = False
    source: str = "form"  # form | prospect
    business_id: Optional[int] = Field(default=None, foreign_key="business.id")  # Joop AI company made from this order
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class PlacementTest(SQLModel, table=True):
    """A training centre's level test. Questions come from the school; answers are graded by code."""

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    code: str = Field(index=True, unique=True)  # public link /test/<code>
    title: str
    scale_text: str = ""  # one band per line: "0-10 A1"
    minutes: int = 20  # time limit, 0 = none
    active: bool = True
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class PlacementQuestion(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    test_id: int = Field(foreign_key="placementtest.id", index=True)
    section: str = ""
    text: str
    options_json: str = "[]"  # list of answer options
    correct: int = 0  # index of the right option
    sort: int = 0


class PlacementAttempt(SQLModel, table=True):
    """One person's test. 'invited' = the AI gave a personal link in a chat; the result goes back to that chat."""

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    test_id: int = Field(foreign_key="placementtest.id", index=True)
    token: str = Field(index=True, unique=True)  # personal link /t/<token>
    conversation_id: Optional[int] = Field(default=None, foreign_key="conversation.id", index=True)
    status: str = "invited"  # invited | started | finished
    name: str = ""
    phone: str = ""
    consent: bool = False
    answers_json: str = ""
    sections_json: str = ""  # {"Грамматика": [right, total], ...}
    score: int = 0
    max_score: int = 0
    level: str = ""
    late: bool = False  # submitted after the time limit
    result_sent: bool = False  # the result reached the customer's chat
    started_at: Optional[NaiveDatetime] = None
    finished_at: Optional[NaiveDatetime] = None
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class WaitlistEntry(SQLModel, table=True):
    """A customer who wanted a time that was not free. Told first when a slot on that day frees up."""

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    conversation_id: Optional[int] = Field(default=None, foreign_key="conversation.id")
    lead_id: Optional[int] = Field(default=None, foreign_key="lead.id")
    day: Optional[date_type] = None  # the day the customer wanted; None = any day soon
    service: str = ""
    customer_name: str = ""
    customer_phone: str = ""
    channel: str = ""
    chat_id: str = ""
    status: str = "waiting"  # waiting | notified | booked | cancelled
    notified_at: Optional[NaiveDatetime] = None
    created_at: NaiveDatetime = Field(default_factory=utcnow, index=True)


class Membership(SQLModel, table=True):
    """A pass or a package of visits ("10 занятий", "5 массажей") that staff sold to a customer."""

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    customer_name: str = ""
    phone_key: str = Field(default="", index=True)  # last 9 digits of the phone, to match chats
    customer_phone: str = ""
    title: str
    visits_total: int = 0  # 0 = unlimited for the period
    visits_used: int = 0
    valid_until: Optional[date_type] = None
    active: bool = True
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class Job(SQLModel, table=True):
    """An item left for work: dry cleaning, a phone repair, tailoring, a car at the service station.
    The customer asks "готово?" in a chat and the AI answers from here."""

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    number: str = Field(index=True)  # receipt number the customer was given
    customer_name: str = ""
    customer_phone: str = ""
    phone_key: str = Field(default="", index=True)  # last 9 digits
    item: str  # what was left and what to do: "Пальто, химчистка"
    status: str = "accepted"  # accepted | in_progress | ready | issued | cancelled
    price: str = ""
    ready_by: Optional[date_type] = None
    note: str = ""  # shown to the customer, e.g. "ждём запчасть"
    conversation_id: Optional[int] = Field(default=None, foreign_key="conversation.id")
    ready_notified: bool = False
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class Stay(SQLModel, table=True):
    """A hotel booking for nights [check_in, check_out) in one room of a room type (a Staff row whose
    group_size is the number of such rooms and capacity the guests per room)."""

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    staff_id: int = Field(foreign_key="staff.id", index=True)
    room_name: str = ""
    check_in: date_type = Field(index=True)
    check_out: date_type
    guests: int = 1
    customer_name: str = ""
    customer_phone: str = ""
    conversation_id: Optional[int] = Field(default=None, foreign_key="conversation.id")
    channel: str = ""
    chat_id: str = ""
    status: str = "booked"  # booked | cancelled
    source: str = "ai"
    created_off_hours: bool = False
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class RoomNight(SQLModel, table=True):
    """One room unit taken for one night. The unique key makes double booking impossible."""

    __table_args__ = (UniqueConstraint("staff_id", "night", "unit"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    staff_id: int = Field(foreign_key="staff.id", index=True)
    stay_id: int = Field(foreign_key="stay.id", index=True)
    night: date_type = Field(index=True)
    unit: int = 0


class Broadcast(SQLModel, table=True):
    """One message from the business to a group of its customers (joop/broadcasts.py)."""

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    text: str
    text_ky: str = ""  # optional Kyrgyz version for customers who write in Kyrgyz
    segment: str = "all"  # all | visited | lapsed | service | no_booking
    segment_arg: str = ""  # the service name, or days for "lapsed"
    status: str = "sending"  # sending | done | cancelled
    total: int = 0
    sent: int = 0
    skipped: int = 0  # not delivered: outside the 24-hour window, unsubscribed meanwhile, or the channel refused
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    finished_at: Optional[NaiveDatetime] = None


class BroadcastDelivery(SQLModel, table=True):
    """One recipient of a broadcast; rows are made when the broadcast starts and sent in batches."""

    __table_args__ = (UniqueConstraint("broadcast_id", "conversation_id"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    broadcast_id: int = Field(foreign_key="broadcast.id", index=True)
    conversation_id: int = Field(foreign_key="conversation.id", index=True)
    status: str = "pending"  # pending | sent | skipped
    sent_at: Optional[NaiveDatetime] = None


class StockWatch(SQLModel, table=True):
    """«Напишем, когда появится» (joop/restock.py): a customer asked for an item that was sold out."""
    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    conversation_id: int = Field(foreign_key="conversation.id", index=True)
    service_id: int = Field(foreign_key="service.id", index=True)
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    notified_at: Optional[NaiveDatetime] = None  # closed: told, or dropped (too old, «стоп», channel refused)
    sent: bool = False  # the «снова в наличии» message reached the customer


class FounderDigest(SQLModel, table=True):
    """The founder's one line a week (joop/founder_digest.py): kept as the journal the strategy asks for."""

    id: Optional[int] = Field(default=None, primary_key=True)
    week_start: date_type = Field(index=True, unique=True)  # the Monday the week began
    text: str
    sent: bool = False  # went to the founder's Telegram (needs FOUNDER_BOT_TOKEN and FOUNDER_CHAT_ID)
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class FounderCallList(SQLModel, table=True):
    """The founder's «позвонить сегодня» of one day (joop/founder_calls.py): the lock that sends it once."""

    id: Optional[int] = Field(default=None, primary_key=True)
    day: date_type = Field(index=True, unique=True)  # Bishkek date
    count: int = 0
    text: str = ""
    sent: bool = False
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class PanelUser(SQLModel, table=True):
    """A staff member's own login to the panel. The company password stays the owner's login.

    Staff work with dialogues, bookings and requests; settings, channels, payment and these logins
    are the owner's (joop/web/accounts.py).
    """

    __table_args__ = (UniqueConstraint("business_id", "login"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    name: str
    login: str
    password_hash: str
    active: bool = True
    staff_id: Optional[int] = Field(default=None, foreign_key="staff.id")  # a master's own login: sees only her bookings, customers and cash
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    last_login_at: Optional[NaiveDatetime] = None


class MissedCall(SQLModel, table=True):
    """A missed call the owner's phone or PBX reported (joop/missed_calls.py): for the dedupe and the owner's results."""

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    phone: str = ""
    conversation_id: Optional[int] = Field(default=None, foreign_key="conversation.id")
    sent: str = ""  # "text" | "template": Joop wrote to the caller in WhatsApp; "": staff were only told to call back
    created_at: NaiveDatetime = Field(default_factory=utcnow, index=True)


# --- deals: long sales on a board of stages (joop/deals.py) -------------------------------------------


class DealPipeline(SQLModel, table=True):
    """A business's board of deal stages. The panel keeps one (the first made); the table allows more later."""

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    name: str = "Продажи"
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class DealStage(SQLModel, table=True):
    """One column of the board. «open» stages are the work; a deal moved to «won» or «lost» is closed."""

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    pipeline_id: int = Field(foreign_key="dealpipeline.id", index=True)
    name: str
    kind: str = "open"  # open | won | lost
    sort: int = 0
    created_at: NaiveDatetime = Field(default_factory=utcnow)


class Deal(SQLModel, table=True):
    """A sale that takes more than one conversation: a flat, a batch, a banquet. Staff move it by hand; sums by code."""

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    stage_id: int = Field(foreign_key="dealstage.id", index=True)
    title: str
    amount: Optional[int] = None  # whole units of `currency`; None = not known yet
    currency: str = "KGS"  # KGS | USD | EUR | RUB | KZT (joop/deals.py, CURRENCIES)
    customer_name: str = ""
    customer_phone: str = ""
    description: str = ""
    lead_id: Optional[int] = Field(default=None, foreign_key="lead.id", index=True)  # the request it was made from
    conversation_id: Optional[int] = Field(default=None, foreign_key="conversation.id")
    user_id: Optional[int] = Field(default=None, foreign_key="paneluser.id")  # the staff login responsible; None = the owner
    lost_reason: str = ""
    sort: int = 0  # place in its column: 0 is the top
    created_by: str = ""
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    updated_at: NaiveDatetime = Field(default_factory=utcnow)
    closed_at: Optional[NaiveDatetime] = None  # moved to a «won» or «lost» stage


class DealEvent(SQLModel, table=True):
    """A line of a deal's history. Stage names are copied in, so a renamed or deleted stage keeps its history."""

    id: Optional[int] = Field(default=None, primary_key=True)
    business_id: int = Field(foreign_key="business.id", index=True)
    deal_id: int = Field(foreign_key="deal.id", index=True)
    kind: str = "note"  # created | moved | won | lost | reopened | note | edited
    text: str = ""
    who: str = ""
    created_at: NaiveDatetime = Field(default_factory=utcnow)
