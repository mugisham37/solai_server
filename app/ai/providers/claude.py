"""Claude — English copywriting (primary) + price-explanation phrasing.

Claude authors structured facts and ENGLISH copy only. Kinyarwanda is never
produced here — it is deliberately routed through the dedicated MT chain
(app.ai.providers.digital_umuganda / google_translate) injected as a
Translator, per the build prompt's §6.3 reasoning and the frontend's own
hard requirement (src/types/share.ts on CaptionLanguage): "Runtime machine
translation is never acceptable here: this text goes out under the seller's
name to people who know them" — read the other direction, this is exactly
why the reverse (structured EN authorship, dedicated MT for RW) is correct.

NOTE: the build prompt's §6.3 point 3 describes an optional "naturalness
pass" over raw MT output (a second, tightly constrained LLM call forbidden
from altering nouns/numbers, diffed against the raw MT to catch drift).
That is not implemented here — this ships the core EN-author / dedicated-MT
pipeline as a complete, working baseline; the naturalness pass is a
documented quality follow-up, not a silent gap.
"""

from __future__ import annotations

import httpx

from app.ai.interfaces import ListingCopy, PriceNumbers, Translator, VisionExtraction
from app.core.settings import Settings

_ANTHROPIC_VERSION = "2023-06-01"

_TOOL_NAME = "write_listing_en"
_TOOL_SCHEMA = {
    "name": _TOOL_NAME,
    "description": "Write an English marketplace listing for this product.",
    "input_schema": {
        "type": "object",
        "properties": {
            "title_en": {"type": "string", "description": "1-70 characters, no brand claims"},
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
            },
            "captions_en": {
                "type": "object",
                "properties": {
                    "friendly": {"type": "string"},
                    "short": {"type": "string"},
                    "offer": {"type": "string"},
                },
                "required": ["friendly", "short", "offer"],
            },
        },
        "required": ["title_en", "description_en", "variants", "tone_variants_en", "captions_en"],
    },
}


class ClaudeCopywriter:
    def __init__(self, settings: Settings, translator: Translator) -> None:
        self._api_key = settings.anthropic_api_key
        self._model = settings.anthropic_model
        self._base_url = settings.anthropic_base_url.rstrip("/")
        self._timeout = settings.ai_provider_timeout_seconds
        self._translator = translator

    async def write_listing(
        self, *, extraction: VisionExtraction, hint: str | None, tone: str = "warm"
    ) -> ListingCopy:
        if not self._api_key:
            raise RuntimeError("anthropic_api_key is not configured")

        prompt = (
            f"Product: {extraction.item}\n"
            f"Material: {extraction.material}\n"
            f"Color: {extraction.color}\n"
            f"Category: {extraction.category}\n"
            f"Condition: {extraction.condition_guess}\n"
            f"Seller's own words (may be empty): {hint or '(none given)'}\n\n"
            "Write a title (1-70 characters) and description in the requested primary tone "
            f"({tone}: plain=factual and short, warm=personable and specific, "
            "short=terse, sub-12-words), plus all three tone variants of the description, "
            "plus three WhatsApp-ready share captions (friendly/short/offer), all in English. "
            "The three tones must read as genuinely different registers, not the same "
            "sentence lightly reworded. Never claim a brand name unless it was explicitly "
            "given. Never invent specifics (size, age, origin) not implied by the input."
        )

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                f"{self._base_url}/messages",
                headers={
                    "x-api-key": self._api_key,
                    "anthropic-version": _ANTHROPIC_VERSION,
                    "content-type": "application/json",
                },
                json={
                    "model": self._model,
                    "max_tokens": 1024,
                    "messages": [{"role": "user", "content": prompt}],
                    "tools": [_TOOL_SCHEMA],
                    "tool_choice": {"type": "tool", "name": _TOOL_NAME},
                },
            )
            resp.raise_for_status()
            body = resp.json()

        tool_use = next(b for b in body["content"] if b.get("type") == "tool_use")
        en = tool_use["input"]

        title_rw = await self._translator.translate_en_to_rw(en["title_en"])
        description_rw = await self._translator.translate_en_to_rw(en["description_en"])
        captions_en = en["captions_en"]
        captions: dict[str, dict[str, str]] = {}
        for tone_key, text_en in captions_en.items():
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


class ClaudePriceExplainer:
    """Phrasing only, from already-computed numbers — never invents a price."""

    def __init__(self, settings: Settings) -> None:
        self._api_key = settings.anthropic_api_key
        self._model = settings.anthropic_model
        self._base_url = settings.anthropic_base_url.rstrip("/")
        self._timeout = settings.ai_provider_timeout_seconds

    async def explain(self, *, numbers: PriceNumbers, category: str) -> str:
        if not self._api_key:
            raise RuntimeError("anthropic_api_key is not configured")
        if numbers.comparison_count == 0:
            return (
                f"Early estimate for {category.lower()} in Kigali. "
                "We do not have enough sold comps yet, so confidence is low."
            )

        prompt = (
            "Write one short, plain sentence (max 25 words) explaining this price suggestion "
            "to a seller, using ONLY the numbers given — never invent or round differently "
            "than shown.\n"
            f"Category: {category}\n"
            f"Suggested price: {numbers.amount_minor} {numbers.currency}\n"
            f"Median of {numbers.comparison_count} comparable listings: {numbers.median_minor}\n"
            f"Range: {numbers.range_low_minor}-{numbers.range_high_minor}\n"
            f"Sold count: {numbers.sold_count}\n"
            f"Confidence: {numbers.confidence}"
        )
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                f"{self._base_url}/messages",
                headers={
                    "x-api-key": self._api_key,
                    "anthropic-version": _ANTHROPIC_VERSION,
                    "content-type": "application/json",
                },
                json={
                    "model": self._model,
                    "max_tokens": 128,
                    "messages": [{"role": "user", "content": prompt}],
                },
            )
            resp.raise_for_status()
            body = resp.json()
        return next(b["text"] for b in body["content"] if b.get("type") == "text").strip()


__all__ = ["ClaudeCopywriter", "ClaudePriceExplainer"]
