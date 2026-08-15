"""Deterministic fake AI providers for local/CI — no external API spend."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from urllib.parse import quote

from app.ai.interfaces import (
    ListingCopy,
    PriceNumbers,
    SceneImage,
    VisionExtraction,
)
from app.core.security import new_id
from app.schemas.generation import SCENE_LABELS

BLOCKED_HINT = re.compile(r"nike|adidas|brand.*original|counterfeit", re.I)


class FakeModerationClient:
    async def moderate_images(
        self, *, image_urls: list[str], hint: str | None
    ) -> VisionExtraction | None:
        text = hint or ""
        if BLOCKED_HINT.search(text):
            return VisionExtraction(
                item="branded goods",
                material="unknown",
                color="unknown",
                category="General goods",
                confidence=0.9,
                policy_blocked=True,
                policy_reason="The photo looks like branded goods being sold as original.",
                policy_rule="Counterfeit or unlicensed brand goods.",
            )
        return None


class FakeVisionAnalyzer:
    async def analyse(
        self, *, image_urls: list[str], hint: str | None
    ) -> VisionExtraction:
        if not image_urls:
            described = (hint or "").strip()
            if not described:
                return VisionExtraction(
                    item="unknown",
                    material="unknown",
                    color="unknown",
                    category="General goods",
                    confidence=0.2,
                    unclear=True,
                    issues=["No photo provided", "Cannot identify the item"],
                )
            # Description-only build: the seller's words are the only evidence,
            # so confidence sits below the photo path but above the unclear cut.
            return VisionExtraction(
                item=described[:80],
                material="as described",
                color="as described",
                category="General goods",
                condition_guess="new",
                confidence=0.6,
            )
        hint_l = (hint or "").lower()
        if "dark" in hint_l or "blur" in hint_l:
            return VisionExtraction(
                item="unknown",
                material="unknown",
                color="unknown",
                category="General goods",
                confidence=0.25,
                unclear=True,
                issues=["Low light", "Photo is unclear"],
            )
        return VisionExtraction(
            item="hand-strung beaded bracelet",
            material="glass beads",
            color="mixed terracotta and cream",
            category="Jewellery · handmade",
            condition_guess="new",
            confidence=0.92,
        )


class FakeTranslator:
    async def translate_en_to_rw(self, text: str) -> str:
        # Placeholder MT stand-in. Real Digital Umuganda / Google Translate in production.
        if "bracelet" in text.lower() or "bead" in text.lower():
            return "Imikufi y'amasaro yakozwe n'intoki i Nyamirambo."
        return f"[RW] {text}"


class FakeCopywriter:
    def __init__(self, translator: FakeTranslator | None = None) -> None:
        self._translator = translator or FakeTranslator()

    async def write_listing(
        self, *, extraction: VisionExtraction, hint: str | None, tone: str = "warm"
    ) -> ListingCopy:
        title_en = extraction.item.title()
        if tone == "plain":
            description_en = (
                f"{extraction.item.capitalize()}. {extraction.material.capitalize()}. "
                "Adjustable. Made to order in any colour."
            )
        elif tone == "short":
            description_en = (
                f"{extraction.material.capitalize()} {extraction.item}. Adjustable. Any colour."
            )
        else:
            description_en = (
                f"{extraction.material.capitalize()} strung by hand in Nyamirambo. "
                "Adjustable, fits most wrists. Made to order in any colour — tell me what you want "
                "and I'll string it the same day."
            )
        title_rw = await self._translator.translate_en_to_rw(title_en)
        description_rw = await self._translator.translate_en_to_rw(description_en)
        captions = {
            "friendly": {
                "en": f"Just listed: {title_en}. Message me on SolAI ✨",
                "rw": f"Nabishyizemo: {title_rw}. Mumbaze kuri SolAI ✨",
            },
            "short": {
                "en": f"{title_en} — available now.",
                "rw": f"{title_rw} — birahari.",
            },
            "offer": {
                "en": f"Fair price on {title_en}. Tap to buy.",
                "rw": f"Igiciro gikwiye kuri {title_rw}. Kanda ugure.",
            },
        }
        return ListingCopy(
            title_en=title_en,
            description_en=description_en,
            title_rw=title_rw,
            description_rw=description_rw,
            variants=["Blue", "Terracotta", "Cream"],
            tone_variants_en={
                "plain": (
                    "Beaded bracelet, hand-strung. Adjustable. Any colour, made to order."
                ),
                "warm": description_en,
                "short": "Hand-strung glass beads. Adjustable. Any colour.",
            },
            captions=captions,
        )


class FakeSceneImageGenerator:
    async def generate_scenes(
        self,
        *,
        source_image_url: str,
        scene_styles: list[str],
        aspect_ratio: str,
        item_hint: str,
    ) -> list[SceneImage]:
        out: list[SceneImage] = []
        for style in scene_styles:
            label = SCENE_LABELS.get(style, style)
            digest = hashlib.sha1(f"{style}:{source_image_url}".encode()).hexdigest()[:10]
            # Deterministic SVG placeholder — real providers overwrite with R2 URLs.
            svg = (
                "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'>"
                f"<rect width='100' height='100' fill='#e8e4dc'/>"
                f"<text x='50' y='50' text-anchor='middle' font-size='8'>{label}</text>"
                "</svg>"
            )
            url = f"data:image/svg+xml,{quote(svg)}"
            out.append(
                SceneImage(
                    scene_style=style,
                    scene_label=label,
                    url=url,
                    thumbnail_url=url,
                    provenance={
                        "generator": "solai-fake",
                        "model": "fake-scene-v1",
                        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                        "parameters": {
                            "sceneLabel": label,
                            "sceneStyle": style,
                            "aspectRatio": aspect_ratio,
                            "itemHint": item_hint,
                            "digest": digest,
                        },
                        "signature": f"fake-{new_id()[:12]}",
                    },
                )
            )
        return out


class FakePriceExplainer:
    async def explain(self, *, numbers: PriceNumbers, category: str) -> str:
        if numbers.comparison_count == 0:
            return (
                f"Early estimate for {category.lower()} in Kigali. "
                "We do not have enough sold comps yet, so confidence is low."
            )
        return numbers.explanation
