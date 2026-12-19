"""A customer's file in the panel (independent review of #410): a video over the 10 MB voice limit opens (Telegram
gives bots up to 20 MB), a file larger still is called too large rather than gone, an MP3, AAC or AMR plays, and an
iPhone photo sent as a file is not served as a video."""

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from joop import db
from joop.channels.base import MAX_MEDIA_BYTES, MAX_VIEW_BYTES, TooLarge
from joop.channels.meta import InstagramClient, WhatsAppClient
from joop.channels.telegram import TelegramClient
from joop.dispatch import process_incoming
from joop.models import Message
from joop.presets import create_business
from joop.web.app import create_app
from joop.web.media import GONE, TOO_BIG, kind_of

from .conftest import NOW_UTC
from .test_customer_media import tg
from .test_web import csrf_of

MB = 1024 * 1024
VIDEO = b"\x00\x00\x00\x18ftypmp42" + b"0" * 100


def _telegram(size: int, content: bytes = VIDEO) -> TelegramClient:
    def handler(request):
        if request.url.path.endswith("/getFile"):
            return httpx.Response(200, json={"ok": True, "result": {"file_path": "v.mp4", "file_size": size}})
        return httpx.Response(200, content=content)
    return TelegramClient(httpx.Client(transport=httpx.MockTransport(handler)), "https://api.telegram.org", "1:T")


def test_staff_may_open_up_to_20_mb_and_voice_stays_at_10():
    assert _telegram(15 * MB).download("V", limit=MAX_VIEW_BYTES) == VIDEO
    with pytest.raises(TooLarge):
        _telegram(15 * MB).download("V")  # recognition keeps its own limit
    with pytest.raises(TooLarge):
        _telegram(25 * MB).download("V", limit=MAX_VIEW_BYTES)
    assert _telegram(0, content=b"x" * (MAX_MEDIA_BYTES + 1)).download("V", limit=MAX_VIEW_BYTES) is not None  # size unknown


def test_whatsapp_and_instagram_take_the_same_limit():
    def handler(request):
        if request.url.host == "graph.test":
            return httpx.Response(200, json={"url": "https://lookaside.fbsbx.com/x", "file_size": 15 * MB})
        return httpx.Response(200, content=VIDEO)
    http = httpx.Client(transport=httpx.MockTransport(handler))
    wa = WhatsAppClient(http, "https://graph.test", "v26.0", "pn-1", "tok")
    assert wa.download("M", limit=MAX_VIEW_BYTES) == VIDEO
    with pytest.raises(TooLarge):
        wa.download("M")
    big = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b"0" * (MAX_MEDIA_BYTES + 1))))
    ig = InstagramClient(big, "https://graph.instagram.test", "v26.0", "ig-1", "tok")
    assert ig.download("https://cdn.fbsbx.com/v/a.mp4", limit=MAX_VIEW_BYTES) is not None
    with pytest.raises(TooLarge):
        ig.download("https://cdn.fbsbx.com/v/a.mp4")


class _Bot:
    def __init__(self, sender, client):
        self.sender, self.client = sender, client

    def send_text(self, chat_id, text, ask_contact=False, drop_contact=False):
        return self.sender.send_text(chat_id, text, ask_contact=ask_contact, drop_contact=drop_contact)

    def download(self, ref, limit=MAX_MEDIA_BYTES):
        return self.client.download(ref, limit=limit)


@pytest.mark.parametrize("size,status,shown", [(15 * MB, 200, None), (25 * MB, 413, TOO_BIG)])
def test_the_panel_opens_a_15_mb_video_and_calls_a_25_mb_one_too_large(settings, rt, engine, size, status, shown):
    with db.new_session() as s:
        b = create_business(s, slug="print", name="Принт", password="print-pass-1", niche="customgoods", demo=True, now_utc=NOW_UTC)
        b.telegram_bot_token = "1:T"
        s.commit()
        bid = b.id
    rt.telegram = lambda business: _Bot(rt.tg, _telegram(size))
    process_incoming(rt, bid, tg(1, video={"file_id": "VID"}), NOW_UTC)
    with db.new_session() as s:
        msg = s.exec(select(Message).where(Message.business_id == bid, Message.role == "customer")).one()
        url = f"/panel/conversations/{msg.conversation_id}/media/{msg.id}"
    with TestClient(create_app(settings, rt, init=False)) as c:
        c.post("/login", data={"slug": "print", "password": "print-pass-1", "csrf": csrf_of(c.get("/login").text)})
        page = c.get(url)
    assert page.status_code == status and GONE not in page.text
    if shown:
        assert shown in page.text
    else:
        assert page.content == VIDEO and page.headers["content-type"] == "video/mp4"


@pytest.mark.parametrize("head,ctype", [
    (b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\xff\xfb" * 50, "audio/mpeg"),  # MP3 with a tag: Telegram «аудио»
    (b"\xff\xfb\x90\x64" + b"\x00" * 50, "audio/mpeg"),  # MP3 without a tag
    (b"\xff\xf1\x50\x80" + b"\x00" * 50, "audio/aac"),  # AAC as WhatsApp sends it
    (b"#!AMR\n" + b"\x00" * 50, "audio/amr"),
    (b"\x00\x00\x00\x20ftypM4A " + b"\x00" * 50, "audio/mp4"),
])
def test_sounds_play(head, ctype):
    assert kind_of(head)[0] == ctype and kind_of(head)[2]


@pytest.mark.parametrize("brand", [b"heic", b"heix", b"mif1"])
def test_an_iphone_photo_is_not_a_video(brand):
    ctype, ext, shown = kind_of(b"\x00\x00\x00\x18ftyp" + brand + b"\x00" * 50)
    assert (ctype, ext, shown) == ("image/heic", "heic", False)  # downloaded: most browsers cannot show HEIC


@pytest.mark.parametrize("brand", [b"isom", b"mp42", b"qt  ", b"3gp5"])
def test_videos_still_play(brand):
    assert kind_of(b"\x00\x00\x00\x18ftyp" + brand + b"\x00" * 50) == ("video/mp4", "mp4", True)


def test_a_jpeg_is_not_taken_for_an_mp3():
    assert kind_of(b"\xff\xd8\xff\xe0" + b"x" * 20)[0] == "image/jpeg"
