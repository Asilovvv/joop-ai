"""The public page has one main button, and it says what a customer comes to this kind of business for.

A hotel, a car rental, a tour agency and a repair shop all had «Задать вопрос», and with a phone in the settings
the button led to that phone, not to the AI that takes the reservation or the request.
"""

from joop.models import Business
from joop.niches import all_packs, get_pack
from joop.web.menu import action_label, channel_links, main_button


def test_the_button_names_the_niches_main_action():
    said = {niche: action_label(get_pack(niche), "ru") for niche in all_packs()}
    assert said["beauty"] == said["dental"] == "Записаться" and said["water"] == said["restaurant"] == "Заказать"
    assert said["hotel"] == said["carrental"] == said["banquet"] == "Забронировать"
    assert said["tours"] == said["cargo"] == said["repair"] == said["other_requests"] == "Оставить заявку"
    assert set(said.values()) == {"Записаться", "Заказать", "Забронировать", "Оставить заявку"}  # nobody is left with a question
    assert action_label(get_pack("hotel"), "ky") == "Брондоо" and action_label(get_pack("tours"), "ky") == "Билдирме калтыруу"


def _button(niche, **fields):
    b = Business(slug="x", name="X", niche=niche, phone="+996 555 123 456", example_ok=True, **fields)
    return main_button(b, channel_links(b, "https://joop.kg", "ru"), "ru", None)


def test_a_reservation_or_a_request_goes_where_the_ai_answers():
    assert _button("hotel") == ("https://joop.kg/c/x", "Забронировать")  # not wa.me on the reception's phone
    assert _button("tours") == ("https://joop.kg/c/x", "Оставить заявку")
    assert _button("hotel", telegram_bot_token="t", telegram_bot_username="ala_too_bot")[0] == "https://t.me/ala_too_bot"
    assert _button("hotel", menu_chat_url="https://wa.me/996555000111") == ("https://wa.me/996555000111", "Забронировать")
    assert _button("water") == ("https://wa.me/996555123456", "Заказать")  # a shop keeps its phone, as before
    assert _button("hotel", bot_enabled=False) == ("https://wa.me/996555123456", "Забронировать")  # no AI: the phone
