"""Config-driven capability → provider chain registry."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from app.ai.interfaces import (
    Copywriter,
    ModerationClient,
    PriceExplainer,
    SceneImageGenerator,
    Translator,
    VisionAnalyzer,
)
from app.ai.providers.fake import (
    FakeCopywriter,
    FakeModerationClient,
    FakePriceExplainer,
    FakeSceneImageGenerator,
    FakeTranslator,
    FakeVisionAnalyzer,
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


def build_providers(settings: Settings) -> AIProviders:
    """Build provider chain.

    Today: fake providers (zero cost). Real Gemini/Claude/Flux adapters register
    here behind settings.ai_provider_mode == "live" in later wiring.
    """
    mode = getattr(settings, "ai_provider_mode", "fake")
    if mode != "fake":
        # Live adapters land in M2 follow-up once API keys are provisioned.
        # Fall through to fake so the pipeline never hard-depends on keys.
        pass

    translator = FakeTranslator()
    return AIProviders(
        moderation=FakeModerationClient(),
        vision=FakeVisionAnalyzer(),
        copywriter=FakeCopywriter(translator),
        translator=translator,
        scenes=FakeSceneImageGenerator(),
        price_explainer=FakePriceExplainer(),
    )


@lru_cache
def get_providers() -> AIProviders:
    return build_providers(get_settings())
