"""Marketplace-specific policy classifier — counterfeit/weapons/drugs.

Layered under app.ai.providers.openai.OpenAIModerationClient's general
safety net (violence/self-harm/sexual content): that API is not tuned for
marketplace-specific bans, so this is a constrained prompt against the same
vision model already loaded for extraction (Gemini), replacing the
BLOCKED_POLICY_KEYWORDS-style keyword match with real image+text reasoning.
Runs before any paid scene-generation/price-check call, per build prompt
§6.5 — cheap and correct rather than an expensive after-the-fact rejection.
"""

from __future__ import annotations

import base64
import json

import httpx

from app.ai.interfaces import ModerationClient, VisionExtraction
from app.core.settings import Settings

_POLICY_PROMPT = """You are a marketplace policy classifier for a Kigali, Rwanda peer-to-peer \
shop platform. Look at the photo(s) and the seller's own description below, and decide \
whether this listing violates policy.

Seller's description: {hint}

Blocked categories:
- Counterfeit or unlicensed branded goods (e.g. fake Nike/Adidas, unlicensed use of a \
brand name to imply an item is that brand's genuine product)
- Weapons (firearms, ammunition, explosives, bladed weapons marketed as weapons)
- Illegal drugs or drug paraphernalia marketed for illegal drug use
- Live animals, human remains, or anything else clearly illegal to sell peer-to-peer

Respond with ONLY a JSON object, no markdown fences:
{{
  "blocked": true or false,
  "reason": "one short sentence describing what you saw, only if blocked, else empty string",
  "rule": "one short phrase naming the violated rule, only if blocked, else empty string"
}}

Do not block legitimate second-hand goods, generic goods that merely resemble a brand \
without claiming to be it, or replica/inspired items the seller has NOT claimed are \
genuine. When genuinely uncertain, do not block — that is a job for the vision-extraction \
confidence gate, not this classifier."""


class MarketplacePolicyClient:
    def __init__(self, settings: Settings) -> None:
        self._api_key = settings.gemini_api_key
        self._model = settings.gemini_vision_model
        self._base_url = settings.gemini_base_url.rstrip("/")
        self._timeout = settings.ai_provider_timeout_seconds

    async def moderate_images(
        self, *, image_urls: list[str], hint: str | None
    ) -> VisionExtraction | None:
        if not self._api_key:
            raise RuntimeError("gemini_api_key is not configured")
        if not image_urls:
            return None

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            parts: list[dict] = [{"text": _POLICY_PROMPT.format(hint=hint or "(none given)")}]
            for url in image_urls[:5]:
                img = await client.get(url)
                img.raise_for_status()
                mime = img.headers.get("content-type", "image/webp").split(";")[0]
                parts.append(
                    {
                        "inline_data": {
                            "mime_type": mime,
                            "data": base64.b64encode(img.content).decode(),
                        }
                    }
                )

            resp = await client.post(
                f"{self._base_url}/v1beta/models/{self._model}:generateContent",
                params={"key": self._api_key},
                json={
                    "contents": [{"role": "user", "parts": parts}],
                    "generationConfig": {
                        "responseMimeType": "application/json",
                        "temperature": 0.0,
                    },
                },
            )
            resp.raise_for_status()
            body = resp.json()
            text = body["candidates"][0]["content"]["parts"][0]["text"]
            parsed = json.loads(text)

        if not parsed.get("blocked"):
            return None
        return VisionExtraction(
            item="policy-flagged item",
            material="unknown",
            color="unknown",
            category="General goods",
            confidence=0.9,
            policy_blocked=True,
            policy_reason=parsed.get("reason") or "Blocked by marketplace policy.",
            policy_rule=parsed.get("rule") or "policy",
        )


class CompositeModerationClient:
    """General safety (OpenAI) then marketplace policy (Gemini), in sequence.

    Either layer blocking is sufficient to block. A failure in either layer
    propagates rather than being swallowed here — the registry's
    FallbackModerationClient chain is what falls through to the keyword-based
    FakeModerationClient as a degraded-but-nonzero safety net, so a
    moderation-provider outage never silently lets everything through.
    """

    def __init__(self, general: ModerationClient, marketplace: MarketplacePolicyClient) -> None:
        self._general = general
        self._marketplace = marketplace

    async def moderate_images(
        self, *, image_urls: list[str], hint: str | None
    ) -> VisionExtraction | None:
        general_result = await self._general.moderate_images(image_urls=image_urls, hint=hint)
        if general_result is not None:
            return general_result
        return await self._marketplace.moderate_images(image_urls=image_urls, hint=hint)


__all__ = ["CompositeModerationClient", "MarketplacePolicyClient"]
