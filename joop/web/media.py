"""A customer's photo, video, file or voice message, opened by staff from the dialogue in the panel.

Joop keeps no copy. The message keeps where its channel holds the file (Message.media_ref: a Telegram file_id, a
WhatsApp media id, an Instagram URL), and this page fetches it from the channel when staff click «Открыть фото».
Only a picture, a video or a sound is shown in the browser; any other file is downloaded, so a page a customer sent
as a «file» never runs on the panel's address. When the channel no longer gives the file, staff are told so.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from ..db import new_session
from ..models import Conversation, Message
from .app import _business, _own, _rt

router = APIRouter()

GONE = "Мессенджер больше не отдаёт этот файл. Попросите клиента прислать его ещё раз."
# The first bytes of what a browser may show (type, extension); anything else is downloaded.
_SHOWN = ((b"\xff\xd8\xff", "image/jpeg", "jpg"), (b"\x89PNG\r\n\x1a\n", "image/png", "png"), (b"GIF8", "image/gif", "gif"),
          (b"OggS", "audio/ogg", "ogg"))


def kind_of(data: bytes) -> tuple[str, str, bool]:
    """(content type, extension, shown in the browser) by the file's own first bytes, never by what a sender claims."""
    for head, ctype, ext in _SHOWN:
        if data.startswith(head):
            return ctype, ext, True
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp", True
    if data[4:8] == b"ftyp":
        return "video/mp4", "mp4", True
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
    data = client.download(ref) if client is not None and hasattr(client, "download") else None
    if not data:  # the bot was changed, or WhatsApp and Instagram no longer keep it
        raise HTTPException(status_code=404, detail=GONE)
    ctype, ext, shown = kind_of(data)
    return Response(data, media_type=ctype, headers={
        "Content-Disposition": f'{"inline" if shown else "attachment"}; filename="joop-{message_id}.{ext}"',
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"})
