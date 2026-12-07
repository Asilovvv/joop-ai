"""The panel's menu shows what the niche does every day; the rest is folded under «Ещё», one tap away.

A new salon saw 26 sections at once, «Склад» and «API и вебхуки» among them. Nothing is switched off: every
section still opens by its link and from «Ещё».
"""

import re

from sqlmodel import select

from joop import db
from joop.models import Business
from joop.niches import all_packs
from joop.web.app import MORE, nav_for, nav_groups, nav_more

from .test_saas import app_client, saas_settings, signup  # noqa: F401 (fixtures)


class _Of:
    def __init__(self, niche):
        self.niche = niche


def _menu(niche):
    groups = dict(nav_groups(nav_for(_Of(niche)), nav_more(_Of(niche))))
    return {k for t, items in groups.items() if t != MORE for _, k, _ in items}, {k for _, k, _ in groups.get(MORE, [])}


def test_each_niche_keeps_its_own_work_in_sight_and_nothing_is_lost():
    for niche in all_packs():
        main, more = _menu(niche)
        assert main | more == {k for _, k, _ in nav_for(_Of(niche))} and not main & more, niche
        assert {"dashboard", "conversations", "customers", "leads", "services", "settings", "channels", "billing"} <= main, niche
        assert len(main) <= 17, (niche, len(main))
    salon, salon_more = _menu("beauty")
    assert {"bookings", "slots", "staff", "memberships"} <= salon and {"stock", "api", "funnel"} <= salon_more
    water, water_more = _menu("water")
    assert {"orders", "stock"} <= water and "bookings" not in water | water_more  # a shop counts its stock
    hotel, _ = _menu("hotel")
    assert "stays" in hotel and "slots" not in hotel


def test_the_page_folds_the_rest_and_opens_it_on_a_section_from_there(app_client):
    signup(app_client)
    page = app_client.get("/panel").text
    folded = re.search(r'<details class="group more">(.*?)</details>', page, re.S)
    assert folded and "Ещё · 10" in folded.group(1) and 'href="/panel/api"' in folded.group(1)
    assert 'href="/panel/bookings"' not in folded.group(1) and 'href="/panel/bookings"' in page
    inside = app_client.get("/panel/funnel")
    assert inside.status_code == 200 and '<details class="group more" open>' in inside.text
