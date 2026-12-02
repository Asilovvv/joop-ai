"""Creating a business, with optional demo data from its niche pack."""

from __future__ import annotations

from datetime import datetime

from sqlmodel import Session, select

from .models import Business
from .niches import get_pack
from .profile import apply_profile, load_profile
from .security import hash_password, new_link_code, new_secret


class SlugTaken(ValueError):
    pass


def create_business(
    session: Session,
    *,
    slug: str,
    name: str,
    password: str,
    niche: str = "dental",
    demo: bool = False,
    now_utc: datetime | None = None,
) -> Business:
    slug = slug.strip().lower()
    if session.exec(select(Business).where(Business.slug == slug)).first():
        raise SlugTaken(slug)
    business = Business(
        slug=slug,
        name=name.strip(),
        niche=niche,
        admin_password_hash=hash_password(password),
        admin_link_code=new_link_code(),
        telegram_secret=new_secret(),
    )
    session.add(business)
    session.flush()
    if demo:
        apply_profile(session, business, load_profile(get_pack(niche).demo_file), now_utc=now_utc)
        business.example_niche = niche
        business.name = name.strip() or business.name
    return business


def showcase(session: Session, business: Business) -> None:
    """A demo on one computer (demo.command): what an owner does in the panel before anyone is shown the product.
    «Это наши настоящие данные» on «Сводка»: the rows still equal to the example count as the business's own, and the
    example's fictional address, phone and description are cleared, not confirmed (app.example_ok). «Прайс онлайн»:
    the public page is open, and where the niche books time customers book on it themselves (menu.menu_save).
    Without the two a QR code leads to a closed page and the page shows no prices."""
    from . import samples

    for field in samples.example_contacts(business):
        setattr(business, field, "")
    business.example_ok = True
    business.menu_enabled = True
    if get_pack(business.niche).has("booking"):
        business.page_booking = True
    session.add(business)
