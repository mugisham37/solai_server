"""Config-driven capability → provider chain registry."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from app.ai.fallback import (
    FallbackCopywriter,
    FallbackModerationClient,
    FallbackPriceExplainer,
    FallbackSceneImageGenerator,
    FallbackTranslator,
    FallbackVisionAnalyzer,
)
from app.ai.interfaces import (
    Copywriter,
    ModerationClient,
    PriceExplainer,
    SceneImageGenerator,
    Translator,
    VisionAnalyzer,
)
from app.ai.providers.claude import ClaudeCopywriter, ClaudePriceExplainer
from app.ai.providers.digital_umuganda import DigitalUmugandaTranslator
from app.ai.providers.fake import (
    FakeCopywriter,
    FakeModerationClient,
    FakePriceExplainer,
    FakeSceneImageGenerator,
    FakeTranslator,
    FakeVisionAnalyzer,
)
from app.ai.providers.flux import FluxSceneImageGenerator
from app.ai.providers.gemini import GeminiVisionAnalyzer
from app.ai.providers.gemini_image import GeminiSceneImageGenerator
from app.ai.providers.google_translate import GoogleTranslateTranslator
from app.ai.providers.moderation import CompositeModerationClient, MarketplacePolicyClient
from app.ai.providers.openai import (
    OpenAICopywriter,
    OpenAIModerationClient,
    OpenAIPriceExplainer,
    OpenAIVisionAnalyzer,
)
from app.core.settings import Settings, get_settings


@dataclass(frozen=True, slots=True)
class AIProviders:
    moderation: ModerationClient
    vision: VisionAnalyzer
    copywriter: Copywriter
    translator: Translator
    scenes: SceneImageGenerator
    price_explainer: PriceExplainer


def _build_fake(settings: Settings) -> AIProviders:
    translator = FakeTranslator()
    return AIProviders(
        moderation=FakeModerationClient(),
        vision=FakeVisionAnalyzer(),
        copywriter=FakeCopywriter(translator),
        translator=translator,
        scenes=FakeSceneImageGenerator(),
        price_explainer=FakePriceExplainer(),
    )


def _build_live(settings: Settings) -> AIProviders:
    retries = settings.ai_provider_max_retries

    # Translator chain: Digital Umuganda (self-hosted MT, primary) -> Google
    # Translate (managed fallback) -> keyword-safe last resort is intentionally
    # NOT included here (per build prompt §6.3, Kinyarwanda must come from a
    # dedicated MT layer, never a general chat completion or a no-op stub).
    translator = FallbackTranslator(
        [
            ("digital-umuganda", DigitalUmugandaTranslator(settings)),
            ("google-translate", GoogleTranslateTranslator(settings)),
        ],
        max_retries=retries,
    )

    vision = FallbackVisionAnalyzer(
        [
            ("gemini", GeminiVisionAnalyzer(settings)),
            ("openai", OpenAIVisionAnalyzer(settings)),
        ],
        max_retries=retries,
    )

    copywriter = FallbackCopywriter(
        [
            ("claude", ClaudeCopywriter(settings, translator)),
            ("openai", OpenAICopywriter(settings, translator)),
        ],
        max_retries=retries,
    )

    scenes = FallbackSceneImageGenerator(
        [
            ("gemini", GeminiSceneImageGenerator(settings)),
            ("flux-kontext", FluxSceneImageGenerator(settings)),
        ],
        max_retries=retries,
    )

    price_explainer = FallbackPriceExplainer(
        [
            ("claude", ClaudePriceExplainer(settings)),
            ("openai", OpenAIPriceExplainer(settings)),
        ],
        max_retries=retries,
    )

    # Moderation: real general safety (OpenAI) + marketplace policy (Gemini)
    # composite as primary; keyword-based FakeModerationClient as the
    # degraded-but-nonzero fallback if the live moderation stack itself
    # errors, so an outage never silently lets everything through.
    moderation = FallbackModerationClient(
        [
            (
                "composite",
                CompositeModerationClient(
                    OpenAIModerationClient(settings), MarketplacePolicyClient(settings)
                ),
            ),
            ("keyword-fallback", FakeModerationClient()),
        ],
        max_retries=0,
    )

    return AIProviders(
        moderation=moderation,
        vision=vision,
        copywriter=copywriter,
        translator=translator,
        scenes=scenes,
        price_explainer=price_explainer,
    )


def build_providers(settings: Settings) -> AIProviders:
    """Build the capability -> provider chain for the configured mode.

    ai_provider_mode="fake" (default): zero-cost deterministic providers for
    local dev/CI. ai_provider_mode="live": real vendor chains per capability,
    each primary+fallback, config-driven per build prompt §6.1 — no model id
    is ever hardcoded in application logic, only read from Settings.
    """
    if settings.ai_provider_mode == "live":
        return _build_live(settings)
    return _build_fake(settings)


@lru_cache
def get_providers() -> AIProviders:
    return build_providers(get_settings())
