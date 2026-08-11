"""Generic provider-chain-with-fallback wrapper for the AI capability Protocols.

Every capability (vision, copy, translation, scenes, moderation, price
explanation) is registered as an ordered chain of (name, provider) pairs.
A call tries the primary provider with a bounded retry; on repeated failure
it falls through to the next provider in the chain before ever surfacing as
an error to the caller. Every attempt is recorded via the existing
solai_provider_calls_total / solai_provider_latency_seconds metrics, labeled
by vendor + operation, so per-provider cost/latency/success-rate is
observable without any extra wiring at the call site.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from app.ai.interfaces import ListingCopy, PriceNumbers, SceneImage, VisionExtraction
from app.core.metrics import observe_provider, timed

ProviderChain = list[tuple[str, object]]


async def call_with_fallback[T](
    chain: ProviderChain,
    *,
    operation: str,
    call: Callable[[object], Awaitable[T]],
    max_retries: int = 1,
) -> T:
    if not chain:
        raise RuntimeError(f"No AI providers configured for {operation}")
    last_exc: Exception | None = None
    for name, provider in chain:
        for _attempt in range(max_retries + 1):
            t = timed()
            try:
                with t:
                    result = await call(provider)
            except Exception as exc:  # noqa: BLE001 — any failure retries/falls through
                last_exc = exc
                observe_provider(name, operation, "error", t.elapsed)
                continue
            observe_provider(name, operation, "ok", t.elapsed)
            return result
    raise RuntimeError(f"All AI providers failed for {operation}") from last_exc


class FallbackVisionAnalyzer:
    def __init__(self, chain: ProviderChain, *, max_retries: int = 1) -> None:
        self._chain = chain
        self._max_retries = max_retries

    async def analyse(self, *, image_urls: list[str], hint: str | None) -> VisionExtraction:
        return await call_with_fallback(
            self._chain,
            operation="vision.analyse",
            max_retries=self._max_retries,
            call=lambda p: p.analyse(image_urls=image_urls, hint=hint),
        )


class FallbackCopywriter:
    def __init__(self, chain: ProviderChain, *, max_retries: int = 1) -> None:
        self._chain = chain
        self._max_retries = max_retries

    async def write_listing(
        self, *, extraction: VisionExtraction, hint: str | None, tone: str = "warm"
    ) -> ListingCopy:
        return await call_with_fallback(
            self._chain,
            operation="copy.write_listing",
            max_retries=self._max_retries,
            call=lambda p: p.write_listing(extraction=extraction, hint=hint, tone=tone),
        )


class FallbackTranslator:
    def __init__(self, chain: ProviderChain, *, max_retries: int = 1) -> None:
        self._chain = chain
        self._max_retries = max_retries

    async def translate_en_to_rw(self, text: str) -> str:
        return await call_with_fallback(
            self._chain,
            operation="translate.en_to_rw",
            max_retries=self._max_retries,
            call=lambda p: p.translate_en_to_rw(text),
        )


class FallbackSceneImageGenerator:
    def __init__(self, chain: ProviderChain, *, max_retries: int = 1) -> None:
        self._chain = chain
        self._max_retries = max_retries

    async def generate_scenes(
        self,
        *,
        source_image_url: str,
        scene_styles: list[str],
        aspect_ratio: str,
        item_hint: str,
    ) -> list[SceneImage]:
        return await call_with_fallback(
            self._chain,
            operation="scenes.generate",
            max_retries=self._max_retries,
            call=lambda p: p.generate_scenes(
                source_image_url=source_image_url,
                scene_styles=scene_styles,
                aspect_ratio=aspect_ratio,
                item_hint=item_hint,
            ),
        )


class FallbackModerationClient:
    """Note: a clean `None` result is success, not failure — only exceptions fall through."""

    def __init__(self, chain: ProviderChain, *, max_retries: int = 1) -> None:
        self._chain = chain
        self._max_retries = max_retries

    async def moderate_images(
        self, *, image_urls: list[str], hint: str | None
    ) -> VisionExtraction | None:
        return await call_with_fallback(
            self._chain,
            operation="moderation.moderate_images",
            max_retries=self._max_retries,
            call=lambda p: p.moderate_images(image_urls=image_urls, hint=hint),
        )


class FallbackPriceExplainer:
    def __init__(self, chain: ProviderChain, *, max_retries: int = 1) -> None:
        self._chain = chain
        self._max_retries = max_retries

    async def explain(self, *, numbers: PriceNumbers, category: str) -> str:
        return await call_with_fallback(
            self._chain,
            operation="price.explain",
            max_retries=self._max_retries,
            call=lambda p: p.explain(numbers=numbers, category=category),
        )


__all__ = [
    "FallbackCopywriter",
    "FallbackModerationClient",
    "FallbackPriceExplainer",
    "FallbackSceneImageGenerator",
    "FallbackTranslator",
    "FallbackVisionAnalyzer",
    "ProviderChain",
    "call_with_fallback",
]
