"""Staff open a customer's photo, video, file or voice message from the dialogue (joop/web/media.py).

A print shop's customer sends the photo to print, a cake shop's the cake she wants: staff saw only «[фото]» in the
panel, and a photo sent to the Telegram bot could not be seen anywhere at all. Now the message keeps where its
channel holds the file, and «Открыть фото» fetches it from there: Joop stores no copy."""

from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db
from joop.channels.meta import parse_instagram, parse_whatsapp
from joop.channels.telegram import parse_update
from joop.dispatch import process_incoming
from joop.models import Business, Conversation, Message
from joop.presets import create_business
from joop.web.app import create_app
from joop.web.media import GONE, kind_of

from .conftest import NOW_UTC
from .test_web import csrf_of

JPEG = b"\xff\xd8\xff\xe0" + b"photo" * 10
PAGE = b"<html><script>alert(1)</script></html>"


class Telegram:
    def __init__(self, sender, files):
        self.sender, self.files, self.asked = sender, files, []

    def send_text(self, chat_id, text, ask_contact=False, drop_contact=False):
        return self.sender.send_text(chat_id, text, ask_contact=ask_contact, drop_contact=drop_contact)

    def download(self, file_id, limit=None):
        self.asked.append(file_id)
        return self.files.get(file_id)


def tg(message_id, **media):
    return parse_update({"update_id": message_id, "message": {"message_id": message_id, "chat": {"id": 42, "type": "private"},
                                                              "from": {"id": 42, "first_name": "Айгуль"}, **media}})


def test_every_channel_keeps_where_a_photo_or_file_lies():
    photo = tg(1, photo=[{"file_id": "SMALL"}, {"file_id": "LARGE"}], caption="Вот такую кружку")
    assert (photo.kind, photo.media_label, photo.media_ref, photo.text) == ("media", "фото", "LARGE", "Вот такую кружку")
    assert tg(2, document={"file_id": "DOC"}).media_ref == "DOC" and tg(3, sticker={"file_id": "ST"}).media_ref == ""
    wa = {"object": "whatsapp_business_account", "entry": [{"changes": [{"field": "messages", "value": {
        "metadata": {"phone_number_id": "pn-1"},
        "messages": [{"from": "996555000111", "id": "wamid.1", "type": "image", "image": {"id": "IMG-1", "caption": "Логотип"}}]}}]}]}
    [(_, m)] = parse_whatsapp(wa)
    assert (m.media_label, m.media_ref, m.text) == ("фото", "IMG-1", "Логотип")
    ig = {"object": "instagram", "entry": [{"id": "ig-1", "messaging": [{"sender": {"id": "u1"}, "recipient": {"id": "ig-1"},
          "message": {"mid": "m1", "attachments": [{"type": "image", "payload": {"url": "https://cdn.fbsbx.com/v/p.jpg"}}]}}]}]}
    [(_, m)] = parse_instagram(ig)
    assert m.media_ref == "https://cdn.fbsbx.com/v/p.jpg"


def test_only_pictures_video_and_sound_open_in_the_browser():
    assert kind_of(JPEG) == ("image/jpeg", "jpg", True) and kind_of(b"\x89PNG\r\n\x1a\n...") == ("image/png", "png", True)
    assert kind_of(b"\x00\x00\x00\x18ftypmp42") == ("video/mp4", "mp4", True) and kind_of(b"OggS...")[2]
    assert kind_of(b"%PDF-1.7") == ("application/pdf", "pdf", False) and kind_of(PAGE) == ("application/octet-stream", "bin", False)


def test_staff_open_the_photo_from_the_dialogue_and_nobody_else_can(settings, rt, engine):
    with db.new_session() as s:
        b = create_business(s, slug="print", name="Принт", password="print-pass-1", niche="customgoods", demo=True, now_utc=NOW_UTC)
        other = create_business(s, slug="other", name="Другой", password="other-pass-1", niche="customgoods", demo=True,
                                now_utc=NOW_UTC)
        b.telegram_bot_token = other.telegram_bot_token = "123:TEST"
        s.commit()
        bid = b.id
    bot = Telegram(rt.tg, {"LARGE": JPEG, "DOC": PAGE})
    rt.telegram = lambda business: bot if business.telegram_bot_token else None
    process_incoming(rt, bid, tg(1, photo=[{"file_id": "SMALL"}, {"file_id": "LARGE"}]), NOW_UTC)
    process_incoming(rt, bid, tg(2, document={"file_id": "DOC"}), NOW_UTC)
    assert bot.asked == []  # nothing is downloaded on arrival: only when staff open it
    with db.new_session() as s:
        conv = s.exec(select(Conversation).where(Conversation.business_id == bid)).one()
        photo, page = s.exec(select(Message).where(Message.conversation_id == conv.id, Message.role == "customer")
                             .order_by(Message.id)).all()
        assert (photo.text, photo.media_ref, page.text, page.media_ref) == ("[фото]", "LARGE", "[файл]", "DOC")
    url = f"/panel/conversations/{conv.id}/media/{photo.id}"
    with TestClient(create_app(settings, rt, init=False)) as c:
        assert c.get(url, follow_redirects=False).status_code == 303  # not logged in: to the login page
        c.post("/login", data={"slug": "other", "password": "other-pass-1", "csrf": csrf_of(c.get("/login").text)})
        assert c.get(url).status_code == 404 and bot.asked == []  # another business: nothing fetched
        c.cookies.clear()
        c.post("/login", data={"slug": "print", "password": "print-pass-1", "csrf": csrf_of(c.get("/login").text)})
        dialogue = c.get(f"/panel/conversations/{conv.id}").text
        assert f'href="{url}" target="_blank" rel="noopener">Открыть фото</a>' in dialogue and ">Открыть файл</a>" in dialogue
        shown = c.get(url)
        assert shown.status_code == 200 and shown.content == JPEG and shown.headers["content-type"] == "image/jpeg"
        assert shown.headers["content-disposition"].startswith("inline") and bot.asked == ["LARGE"]
        downloaded = c.get(f"/panel/conversations/{conv.id}/media/{page.id}")  # a web page sent as a file never runs here
        assert downloaded.headers["content-type"] == "application/octet-stream"
        assert downloaded.headers["content-disposition"].startswith("attachment") and downloaded.headers["x-content-type-options"] == "nosniff"
        bot.files.clear()  # the bot changed, or the messenger no longer keeps it
        assert GONE in c.get(url).text
        assert c.get(f"/panel/conversations/{conv.id}/media/999").status_code == 404
