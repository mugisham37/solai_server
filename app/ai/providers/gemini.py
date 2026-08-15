"""Gemini — vision extraction (primary). Native multimodal, JSON output mode.

Model id is a config value (app.core.settings.Settings.gemini_vision_model) —
Gemini's GA model lineup rotates fast enough that a name current at write
time can be scheduled for shutdown within a single product's build window.
Re-verify the default against https://ai.google.dev/gemini-api/docs/models
before deploying to production.
"""

from __future__ import annotations

import base64
import json

import httpx

from app.ai.interfaces import VisionExtraction
from app.core.settings import Settings

_ALLOWED_CATEGORIES = (
    "Jewellery · handmade",
    "Repairs · service",
    "Food · made to order",
    "Clothing · resale",
    "Beauty · service",
    "Creative · service",
    "Classes · booking",
    "General goods",
)

_VISION_PROMPT = """You are looking at photos of a single product a seller in Kigali, Rwanda \
wants to list for sale. Identify what it is, precisely and honestly.

Seller's own description (may be empty, may be wrong — verify against the photo): {hint}

Respond with ONLY a JSON object, no markdown fences, matching exactly this shape:
{{
  "item": "short noun phrase for what the item is",
  "material": "primary material, e.g. glass beads, cotton, leather",
  "color": "dominant color(s)",
  "category": "one of: {categories}",
  "condition_guess": "one of: new, used-good, used-fair",
  "confidence": 0.0 to 1.0, how confident you are this identification is correct,
  "unclear": true only if the photo itself is the problem (low light, blurry, \
more than one unrelated item, item not visible) — set confidence low in that case too,
  "issues": ["short phrase per problem"] if unclear is true, else []
}}

Do not guess a brand. Do not invent details you cannot see. If you are not confident, \
say so honestly via a low confidence value rather than fabricating specifics."""

_DESCRIPTION_PROMPT = """A seller in Kigali, Rwanda is listing a product and has given only \
a written description — there is no photo. Identify the product from their words.

Seller's description: {hint}

Respond with ONLY a JSON object, no markdown fences, matching exactly this shape:
{{
  "item": "short noun phrase for what the item is",
  "material": "primary material if stated or clearly implied, else \\"as described\\"",
  "color": "colour if stated, else \\"as described\\"",
  "category": "one of: {categories}",
  "condition_guess": "one of: new, used-good, used-fair",
  "confidence": 0.0 to 1.0, how confident you are this identification is correct,
  "unclear": true only if the description is too vague to identify any product at all,
  "issues": ["short phrase per problem"] if unclear is true, else []
}}

Do not guess a brand. Do not invent details the seller did not give — say \\"as described\\" \
instead. Without a photo you cannot verify anything, so keep confidence moderate at best."""


class GeminiVisionAnalyzer:
    def __init__(self, settings: Settings) -> None:
        self._api_key = settings.gemini_api_key
        self._model = settings.gemini_vision_model
        self._base_url = settings.gemini_base_url.rstrip("/")
        self._timeout = settings.ai_provider_timeout_seconds

    async def analyse(self, *, image_urls: list[str], hint: str | None) -> VisionExtraction:
        described = (hint or "").strip()
        if not image_urls and not described:
            return VisionExtraction(
                item="unknown",
                material="unknown",
                color="unknown",
                category="General goods",
                confidence=0.0,
                unclear=True,
                issues=["No photo provided"],
            )
        if not self._api_key:
            raise RuntimeError("gemini_api_key is not configured")

        # No photo but a description is the seller's "build from description"
        # path, not a failure — same schema, text only.
        prompt = _VISION_PROMPT if image_urls else _DESCRIPTION_PROMPT

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            parts: list[dict] = [
                {
                    "text": prompt.format(
                        hint=described or "(none given)",
                        categories=", ".join(_ALLOWED_CATEGORIES),
                    )
                }
            ]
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
                        "temperature": 0.2,
                    },
                },
            )
            resp.raise_for_status()
            body = resp.json()
            text = body["candidates"][0]["content"]["parts"][0]["text"]
            parsed = json.loads(text)
            if parsed.get("category") not in _ALLOWED_CATEGORIES:
                parsed["category"] = "General goods"
            return VisionExtraction.model_validate(parsed)


__all__ = ["GeminiVisionAnalyzer"]
