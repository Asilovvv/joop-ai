"""A customer's photo, video, file or voice message, opened by staff from the dialogue in the panel.

Joop keeps no copy. The message keeps where its channel holds the file (Message.media_ref: a Telegram file_id, a
WhatsApp media id, an Instagram URL), and this page fetches it from the channel when staff click «Открыть фото».
Only a picture, a video or a sound is shown in the browser; any other file is downloaded, so a page a customer sent
as a «file» never runs on the panel's address. When the channel no longer gives the file, staff are told so.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from ..channels.base import MAX_VIEW_BYTES, TooLarge
from ..db import new_session
from ..models import Conversation, Message
from .app import _business, _own, _rt

router = APIRouter()

GONE = "Мессенджер больше не отдаёт этот файл. Попросите клиента прислать его ещё раз."
TOO_BIG = (f"Файл больше {MAX_VIEW_BYTES // (1024 * 1024)} МБ: здесь такие не открываются, и прислать его ещё раз не поможет. "
           "Попросите клиента прислать ссылку на файл или файл поменьше.")
# The first bytes of what a browser may show (type, extension); anything else is downloaded.
_SHOWN = ((b"\xff\xd8\xff", "image/jpeg", "jpg"), (b"\x89PNG\r\n\x1a\n", "image/png", "png"), (b"GIF8", "image/gif", "gif"),
          (b"OggS", "audio/ogg", "ogg"), (b"ID3", "audio/mpeg", "mp3"), (b"#!AMR", "audio/amr", "amr"))
# ISO media (bytes 4-8 «ftyp»): the brand at 8-12 tells a video from a sound or an iPhone photo
_VIDEO_BRANDS = {b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"M4V ", b"M4VH", b"M4VP", b"dash",
                 b"qt  ", b"3gp4", b"3gp5", b"3gp6", b"3g2a", b"msnv"}
_AUDIO_BRANDS = {b"M4A ", b"M4B "}
_PHOTO_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1", b"avif"}


def kind_of(data: bytes) -> tuple[str, str, bool]:
    """(content type, extension, shown in the browser) by the file's own first bytes, never by what a sender claims."""
    for head, ctype, ext in _SHOWN:
        if data.startswith(head):
            return ctype, ext, True
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp", True
    if data[4:8] == b"ftyp":
        brand = data[8:12]
        if brand in _AUDIO_BRANDS:
            return "audio/mp4", "m4a", True
        if brand in _PHOTO_BRANDS:  # most browsers cannot show HEIC: downloaded, the computer opens it
            return ("image/avif", "avif", True) if brand == b"avif" else ("image/heic", "heic", False)
        if brand in _VIDEO_BRANDS:
            return "video/mp4", "mp4", True
        return "application/octet-stream", "bin", False
    if len(data) > 1 and data[0] == 0xFF and data[1] & 0xF6 == 0xF0:  # ADTS: AAC without a container
        return "audio/aac", "aac", True
    if len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0:  # an MPEG audio frame: MP3 without ID3
        return "audio/mpeg", "mp3", True
    if data.startswith(b"%PDF"):
        return "application/pdf", "pdf", False
    return "application/octet-stream", "bin", False


def link_label(text: str) -> str:
    """The link under a customer's message, by the label the engine stored: «[фото] …», «[голосовое] …»."""
    label = text[1:text.index("]")] if text.startswith("[") and "]" in text else ""
    if label.startswith(("голосов", "аудио")):
        return "Прослушать"
    if label.startswith("видео"):
        return "Открыть видео"
    if label == "файл":
        return "Открыть файл"
    return "Открыть фото"


@router.get("/panel/conversations/{conv_id}/media/{message_id}")
def customer_media(request: Request, conv_id: int, message_id: int):
    with new_session() as s:
        b = _business(s, request)
        conv = _own(s, Conversation, conv_id, b.id)
        msg = s.get(Message, message_id)
        if msg is None or msg.conversation_id != conv.id or msg.role != "customer" or not msg.media_ref:
            raise HTTPException(status_code=404)
        client, ref = _rt(request).channel_client(b, conv.channel), msg.media_ref
    try:
        data = client.download(ref, limit=MAX_VIEW_BYTES) if client is not None and hasattr(client, "download") else None
    except TooLarge:
        raise HTTPException(status_code=413, detail=TOO_BIG) from None
    if not data:  # the bot was changed, or WhatsApp and Instagram no longer keep it
        raise HTTPException(status_code=404, detail=GONE)
    ctype, ext, shown = kind_of(data)
    return Response(data, media_type=ctype, headers={
        "Content-Disposition": f'{"inline" if shown else "attachment"}; filename="joop-{message_id}.{ext}"',
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"})
