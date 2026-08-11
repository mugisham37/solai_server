"""Google Cloud Translation API — managed Kinyarwanda MT fallback.

`rw` has been a supported target language since Google's 2022 language
expansion; production-grade SLA, used when the self-hosted Digital Umuganda
primary is unavailable or under-resourced. Still a dedicated MT call, never
a general chat-completion — numbers/nouns pass through the same way either
provider is used.
"""

from __future__ import annotations

import httpx

from app.core.settings import Settings


class GoogleTranslateTranslator:
    def __init__(self, settings: Settings) -> None:
        self._api_key = settings.google_translate_api_key
        self._base_url = settings.google_translate_base_url
        self._timeout = settings.ai_provider_timeout_seconds

    async def translate_en_to_rw(self, text: str) -> str:
        if not self._api_key:
            raise RuntimeError("google_translate_api_key is not configured")

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                self._base_url,
                params={"key": self._api_key},
                json={"q": text, "source": "en", "target": "rw", "format": "text"},
            )
            resp.raise_for_status()
            body = resp.json()
        return str(body["data"]["translations"][0]["translatedText"]).strip()


__all__ = ["GoogleTranslateTranslator"]
