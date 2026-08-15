"""OpenAI — vision-extraction fallback (Structured Outputs) + general moderation.

Structured Outputs strict JSON-schema mode is the most mature schema-
enforcement mechanism of the major vendors, which is specifically valuable
as a fallback here: a malformed extraction should hard-fail into `unclear`
rather than silently propagate bad data downstream. Model id is a config
value (Settings.openai_vision_model) — see build prompt §6.1.
"""

from __future__ import annotations

import json

import httpx

from app.ai.interfaces import ListingCopy, PriceNumbers, Translator, VisionExtraction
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

_VISION_SCHEMA = {
    "type": "object",
    "properties": {
        "item": {"type": "string"},
        "material": {"type": "string"},
        "color": {"type": "string"},
        "category": {"type": "string", "enum": list(_ALLOWED_CATEGORIES)},
        "condition_guess": {"type": "string", "enum": ["new", "used-good", "used-fair"]},
        "confidence": {"type": "number"},
        "unclear": {"type": "boolean"},
        "issues": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "item",
        "material",
        "color",
        "category",
        "condition_guess",
        "confidence",
        "unclear",
        "issues",
    ],
    "additionalProperties": False,
}

_SYSTEM_PROMPT = (
    "Identify the product in these photos precisely and honestly for a Kigali, Rwanda "
    "marketplace listing. Do not guess a brand. Do not invent details you cannot see — "
    "reflect uncertainty via a low confidence value, and set unclear=true only when the "
    "photo itself is the problem (low light, blurry, more than one unrelated item)."
)

_DESCRIPTION_SYSTEM_PROMPT = (
    "A seller in Kigali, Rwanda is listing a product from a written description only — "
    "there is no photo. Identify the product from their words. Do not guess a brand and "
    "do not invent details they did not give; answer 'as described' for unstated material "
    "or colour. Nothing can be verified without a photo, so keep confidence moderate at "
    "best, and set unclear=true only when the description identifies no product at all."
)


class OpenAIVisionAnalyzer:
    def __init__(self, settings: Settings) -> None:
        self._api_key = settings.openai_api_key
        self._model = settings.openai_vision_model
        self._base_url = settings.openai_base_url.rstrip("/")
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
            raise RuntimeError("openai_api_key is not configured")

        content: list[dict] = [
            {"type": "text", "text": f"Seller's own description: {described or '(none given)'}"}
        ]
        for url in image_urls[:5]:
            content.append({"type": "image_url", "image_url": {"url": url}})

        # No photo but a description is the seller's "build from description"
        # path, not a failure — same schema, text only.
        system_prompt = _SYSTEM_PROMPT if image_urls else _DESCRIPTION_SYSTEM_PROMPT

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                f"{self._base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={
                    "model": self._model,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": content},
                    ],
                    "response_format": {
                        "type": "json_schema",
                        "json_schema": {
                            "name": "vision_extraction",
                            "schema": _VISION_SCHEMA,
                            "strict": True,
                        },
                    },
                },
            )
            resp.raise_for_status()
            body = resp.json()
            text = body["choices"][0]["message"]["content"]
            return VisionExtraction.model_validate(json.loads(text))


class OpenAIModerationClient:
    """General safety layer (violence/self-harm/sexual content, text+image).

    Layered under a marketplace-specific classifier for counterfeit/weapons/
    drugs bans (see app.ai.providers.moderation) — this catches the broad,
    vendor-maintained categories; the marketplace classifier catches what a
    general moderation model isn't tuned for.
    """

    def __init__(self, settings: Settings) -> None:
        self._api_key = settings.openai_api_key
        self._model = settings.openai_moderation_model
        self._base_url = settings.openai_base_url.rstrip("/")
        self._timeout = settings.ai_provider_timeout_seconds

    async def moderate_images(
        self, *, image_urls: list[str], hint: str | None
    ) -> VisionExtraction | None:
        if not self._api_key:
            raise RuntimeError("openai_api_key is not configured")

        inputs: list[dict] = []
        if hint:
            inputs.append({"type": "text", "text": hint})
        for url in image_urls[:5]:
            inputs.append({"type": "image_url", "image_url": {"url": url}})
        if not inputs:
            return None

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                f"{self._base_url}/moderations",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={"model": self._model, "input": inputs},
            )
            resp.raise_for_status()
            body = resp.json()
            for result in body.get("results", []):
                if not result.get("flagged"):
                    continue
                categories = [k for k, v in result.get("categories", {}).items() if v]
                return VisionExtraction(
                    item="flagged content",
                    material="unknown",
                    color="unknown",
                    category="General goods",
                    confidence=0.95,
                    policy_blocked=True,
                    policy_reason="This photo was flagged by content moderation.",
                    policy_rule=", ".join(categories) or "policy",
                )
        return None


_LISTING_SCHEMA = {
    "type": "object",
    "properties": {
        "title_en": {"type": "string"},
        "description_en": {"type": "string"},
        "variants": {"type": "array", "items": {"type": "string"}},
        "tone_variants_en": {
            "type": "object",
            "properties": {
                "plain": {"type": "string"},
                "warm": {"type": "string"},
                "short": {"type": "string"},
            },
            "required": ["plain", "warm", "short"],
            "additionalProperties": False,
        },
        "captions_en": {
            "type": "object",
            "properties": {
                "friendly": {"type": "string"},
                "short": {"type": "string"},
                "offer": {"type": "string"},
            },
            "required": ["friendly", "short", "offer"],
            "additionalProperties": False,
        },
    },
    "required": ["title_en", "description_en", "variants", "tone_variants_en", "captions_en"],
    "additionalProperties": False,
}


class OpenAICopywriter:
    """Fallback for Claude — English only; Kinyarwanda comes from the injected Translator."""

    def __init__(self, settings: Settings, translator: Translator) -> None:
        self._api_key = settings.openai_api_key
        self._model = settings.openai_vision_model
        self._base_url = settings.openai_base_url.rstrip("/")
        self._timeout = settings.ai_provider_timeout_seconds
        self._translator = translator

    async def write_listing(
        self, *, extraction: VisionExtraction, hint: str | None, tone: str = "warm"
    ) -> ListingCopy:
        if not self._api_key:
            raise RuntimeError("openai_api_key is not configured")

        prompt = (
            f"Product: {extraction.item}\nMaterial: {extraction.material}\n"
            f"Color: {extraction.color}\nCategory: {extraction.category}\n"
            f"Condition: {extraction.condition_guess}\n"
            f"Seller's own words: {hint or '(none given)'}\n\n"
            f"Write an English marketplace listing, primary tone={tone}, plus all three "
            "tone variants and three WhatsApp share captions (friendly/short/offer). Never "
            "claim a brand unless explicitly given. Never invent unseen specifics."
        )
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                f"{self._base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={
                    "model": self._model,
                    "messages": [{"role": "user", "content": prompt}],
                    "response_format": {
                        "type": "json_schema",
                        "json_schema": {
                            "name": "listing_en",
                            "schema": _LISTING_SCHEMA,
                            "strict": True,
                        },
                    },
                },
            )
            resp.raise_for_status()
            en = json.loads(resp.json()["choices"][0]["message"]["content"])

        title_rw = await self._translator.translate_en_to_rw(en["title_en"])
        description_rw = await self._translator.translate_en_to_rw(en["description_en"])
        captions: dict[str, dict[str, str]] = {}
        for tone_key, text_en in en["captions_en"].items():
            captions[tone_key] = {
                "en": text_en,
                "rw": await self._translator.translate_en_to_rw(text_en),
            }

        return ListingCopy(
            title_en=en["title_en"],
            description_en=en["description_en"],
            title_rw=title_rw,
            description_rw=description_rw,
            variants=en.get("variants", []),
            tone_variants_en=en["tone_variants_en"],
            captions=captions,
        )


class OpenAIPriceExplainer:
    def __init__(self, settings: Settings) -> None:
        self._api_key = settings.openai_api_key
        self._model = settings.openai_vision_model
        self._base_url = settings.openai_base_url.rstrip("/")
        self._timeout = settings.ai_provider_timeout_seconds

    async def explain(self, *, numbers: PriceNumbers, category: str) -> str:
        if not self._api_key:
            raise RuntimeError("openai_api_key is not configured")
        if numbers.comparison_count == 0:
            return (
                f"Early estimate for {category.lower()} in Kigali. "
                "We do not have enough sold comps yet, so confidence is low."
            )
        prompt = (
            "Write one short, plain sentence (max 25 words) explaining this price suggestion "
            "to a seller, using ONLY the numbers given.\n"
            f"Category: {category}\nSuggested price: {numbers.amount_minor} {numbers.currency}\n"
            f"Median of {numbers.comparison_count} comparables: {numbers.median_minor}\n"
            f"Range: {numbers.range_low_minor}-{numbers.range_high_minor}\n"
            f"Sold count: {numbers.sold_count}\nConfidence: {numbers.confidence}"
        )
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                f"{self._base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={"model": self._model, "messages": [{"role": "user", "content": prompt}]},
            )
            resp.raise_for_status()
            return resp.json()["choices"][0]["message"]["content"].strip()


__all__ = [
    "OpenAICopywriter",
    "OpenAIModerationClient",
    "OpenAIPriceExplainer",
    "OpenAIVisionAnalyzer",
]
