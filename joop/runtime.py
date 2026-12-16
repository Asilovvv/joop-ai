"""Shared runtime objects: settings, HTTP client, language model and channel clients.

Tests replace the factory methods with fakes that record what would be sent.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx

from .agent.llm import AnthropicLLM, LLMClient, LLMError
from .channels.meta import InstagramClient, WhatsAppClient
from .channels.telegram import TelegramClient
from .config import Settings
from .models import Business

if TYPE_CHECKING:
    from .altegio import AltegioClient


class Runtime:
    def __init__(self, settings: Settings, http: httpx.Client | None = None, llm: LLMClient | None = None) -> None:
        self.settings = settings
        self.http = http or httpx.Client(timeout=20.0)
        self._llm = llm
        # Businesses whose Telegram bot this process asks for messages itself (long polling: python -m joop dev, which
        # demo.command runs). Their bot answers without a webhook, so without a public https address.
        self.polled: set[int] = set()
        from . import health

        health.use_provider(settings.model_api_name)

    @property
    def can_answer(self) -> bool:
        """A model can be called at all: the provider in use has its key (or a test, the evaluation or a recording
        handed this runtime a model of its own). It says nothing of whether the call will succeed: the balance and
        the provider's own failures are joop/health.py."""
        return self._llm is not None or bool(self.settings.model_key)

    def get_llm(self) -> LLMClient:
        if self._llm is None:
            if not self.settings.model_key:
                raise LLMError(f"{self.settings.model_key_name} is not set")
            if self.settings.llm_provider == "openai":
                from .agent.openai_compat import OpenAICompatLLM

                self._llm = OpenAICompatLLM(self.settings.llm_base_url, self.settings.llm_api_key, self.settings.model)
                return self._llm
            self._llm = AnthropicLLM(
                api_key=self.settings.anthropic_api_key,
                model=self.settings.model,
                thinking=self.settings.thinking,
                effort=self.settings.effort,
            )
        return self._llm

    def altegio(self, business: Business) -> "AltegioClient | None":
        """Client for the salon's Altegio location: its own partner token if it set one, else Joop's."""
        from .altegio import AltegioClient

        token = business.altegio_token or self.settings.altegio_partner_token
        if not business.altegio_location_id or not token:
            return None
        return AltegioClient(self.http, token, self.settings.altegio_api_base)

    def transcriber(self):
        """Speech-to-text for voice messages, or None when it is not set up (joop/voice.py)."""
        from .voice import make_transcriber

        return make_transcriber(self.settings, self.http)

    def crm(self, business: Business):
        """amoCRM / Kommo client for the business's account, or None when it is not connected (joop/crm.py)."""
        from .crm import AmoClient, base_url

        base = base_url(business.crm_domain)
        if not base or not business.crm_token:
            return None
        return AmoClient(self.http, base, business.crm_token)

    def business_os(self, business: Business):
        """Business OS client for the company's key, or None when it is not connected (joop/business_os.py)."""
        from .business_os import BosClient

        if not self.settings.business_os_url or not business.bos_key:
            return None
        return BosClient(self.http, self.settings.business_os_url, business.bos_key)

    def telegram(self, business: Business) -> TelegramClient | None:
        if not business.telegram_bot_token:
            return None
        return TelegramClient(self.http, self.settings.telegram_api_base, business.telegram_bot_token)

    def whatsapp(self, business: Business) -> WhatsAppClient | None:
        if not (business.wa_phone_number_id and business.wa_access_token):
            return None
        return WhatsAppClient(
            self.http,
            self.settings.whatsapp_api_base,
            self.settings.graph_api_version,
            business.wa_phone_number_id,
            business.wa_access_token,
        )

    def instagram(self, business: Business) -> InstagramClient | None:
        if not (business.ig_account_id and business.ig_access_token):
            return None
        return InstagramClient(
            self.http,
            self.settings.instagram_api_base,
            self.settings.graph_api_version,
            business.ig_account_id,
            business.ig_access_token,
        )

    def channel_client(self, business: Business, channel: str):
        factory = {"telegram": self.telegram, "whatsapp": self.whatsapp, "instagram": self.instagram}.get(channel)
        return factory(business) if factory else None
