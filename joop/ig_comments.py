"""Instagram comments answered in Direct: «сколько стоит?» under a reel becomes a dialogue with the AI.

In Bishkek a salon sells in Instagram, and the first question is often a comment under a post, not a message.
Meta lets a business answer a comment privately, once, within seven days (a "private reply" addressed by the
comment id); from then on the person's Direct thread is an ordinary conversation. Code decides which comments
deserve a Direct message: a question (there is a «?») or one of the business's keywords («цена», «запись»…; by
default the sphere's own: «заказать» under a flower shop's post, «забронировать» under a hotel's) at the start of a word; «Красиво!», «Записалась, спасибо!» and «Не стоит благодарности» are left alone. The AI
answers the question as it would in Direct, a short public reply under the comment («Ответили вам в Директ»)
tells the person where to look, and anything further is the usual dialogue. The business's own comments — the
pointer Joop posts, the owner answering under a post — never come back as questions (joop/web/app.py).
Off by default (`Business.ig_comments`); needs the «comments» webhook field and the instagram_manage_comments
permission in the Meta app (docs/channels.md). Manychat charges from $39 a month for the same trigger.
"""

from __future__ import annotations

import re

from .models import Business
from .niches import get_pack

# Every sphere's base: people write «Запишите нас на квест» to a karaoke and «Коттеджге жазылгым келет» to a hotel too.
DEFAULT_KEYWORDS = "цена, прайс, сколько, запись, записаться, запиши, свободно, окно, канча, баасы, жазыл"
# What the sphere's customers write besides: a table, goods, a room, a call back. «жеткир» (жеткирүү) and «брон»
# (брондоо): проверить носителю.
_ADDS = {
    "place": ["бронь", "забронировать", "брон"],  # a café adds «столик» (Pack.serves_tables)
    "order": ["заказ", "заказать", "доставка", "наличие", "жеткир"],
    "stay": ["бронь", "забронировать", "даты", "брон"],
    "request": ["стоимость", "заявка", "заказ"],
}
DEFAULT_PUBLIC_REPLY = "Ответили вам в Директ"
# A comment that opens with thanks or with what the customer already did asks nothing: «Записалась, спасибо!»,
# «Заказала у вас букет — очень красивый», «Бронировали номер в августе, всё понравилось». Past tense only:
# «Заказываю торт на субботу» is an order.
_CLOSING = re.compile(r"^\W*(спасибо|благодарю|рахмат|записал|заказал|заказывал|бронировал|забронировал|оплатил)", re.I)
_ASKING = re.compile(r"скажите|подскажите|можно|есть|хочу|хотим|сколько|какая|какой|когда|канча|барбы|болобу", re.I)


def default_keywords(niche: str | None) -> str:
    """The list used while the owner typed none: the base, and what the sphere's customers write besides — under
    a flower shop's post «заказать» and «доставка», under a hotel's «забронировать»."""
    pack = get_pack(niche)
    kinds = ((["place"] if pack.has("booking") and pack.books_places else [])
             + (["order"] if pack.has("order") else []) + (["stay"] if pack.has("stay") else []))
    if not (pack.has("booking") or kinds):
        kinds = ["request"]
    words = DEFAULT_KEYWORDS.split(", ") + [w for k in kinds for w in _ADDS[k]] + (["столик"] if pack.serves_tables else [])
    return ", ".join(dict.fromkeys(words))


def keywords(business: Business) -> list[str]:
    raw = business.ig_comment_keywords if business.ig_comment_keywords.strip() else default_keywords(business.niche)
    return [k.strip().lower() for k in raw.split(",") if k.strip()]


def wanted(business: Business, text: str) -> bool:
    """A comment worth a Direct message: the feature is on and the comment asks something."""
    if not business.ig_comments:
        return False
    t = (text or "").strip().lower()
    if not t:
        return False
    if "?" in t:
        return True
    m = _CLOSING.match(t)
    # «Спасибо, скажите цену» still asks; «Записалась, спасибо!» and «Спасибо, запись прошла отлично» do not
    if m and not _ASKING.search(t[m.end():]):
        return False
    # the keyword may be the verb the comment opens with: «Заказали торт на субботу, когда можно забрать» under a
    # bakery's post, «Бронировали номер на август, можно ли перенести» under a hotel's
    return any(re.search(r"(?<!\w)" + re.escape(_stem(k)), t) for k in keywords(business))


def _stem(k: str) -> str:
    """«цена» matches «цену», «запись» matches «записи»: the keyword without its ending, for words long enough."""
    return k.rstrip("аяыиеуюоьй") if len(k) >= 4 else k


def own(business: Business, text: str, user_name: str) -> bool:
    """The business's own comment: the pointer Joop posted, or anything from the business's own username."""
    if text.strip() and text.strip() == business.ig_comment_public_reply.strip():
        return True
    return bool(business.ig_username) and user_name.strip().casefold() == business.ig_username.strip().casefold()
