"""Gemini image model — identity-preserving scene compositing (primary).

This is image *editing* (keep the seller's actual product recognizable,
change only the background/context), not text-to-image from a blank
canvas — the whole point of Gemini's multi-image-blend / subject-
consistency image models ("Nano Banana" lineage). Model id is a config
value (Settings.gemini_image_model): Google's image-model lineup is being
actively rotated (older preview ids scheduled for shutdown) — re-verify
against https://ai.google.dev/gemini-api/docs/models before deploying.
"""

from __future__ import annotations

import base64
import hashlib
from datetime import datetime, timezone

import httpx

from app.ai.interfaces import SceneImage
from app.core.settings import Settings
from app.schemas.generation import SCENE_LABELS
from app.storage.s3 import S3StorageClient, generated_scene_object_key

_SCENE_PROMPTS: dict[str, str] = {
    "clean-white": "a clean, seamless white studio backdrop, soft even lighting",
    "market-stall": "displayed on a wooden market stall table in Kigali, natural daylight",
    "on-the-wrist": "worn on a person's wrist, candid natural lighting, hands only, no face",
    "flat-lay": "arranged in a flat-lay composition on a neutral textured surface, top-down",
    "outdoors-kigali": "outdoors in Kigali, greenery in soft-focus background, daylight",
    "held-in-hand": "held in an open hand, close-up, natural lighting, no face",
}


class GeminiSceneImageGenerator:
    def __init__(self, settings: Settings) -> None:
        self._api_key = settings.gemini_api_key
        self._model = settings.gemini_image_model
        self._base_url = settings.gemini_base_url.rstrip("/")
        self._timeout = settings.ai_provider_timeout_seconds
        self._storage = S3StorageClient(settings)

    async def generate_scenes(
        self,
        *,
        source_image_url: str,
        scene_styles: list[str],
        aspect_ratio: str,
        item_hint: str,
    ) -> list[SceneImage]:
        if not self._api_key:
            raise RuntimeError("gemini_api_key is not configured")

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            source = await client.get(source_image_url)
            source.raise_for_status()
            source_mime = source.headers.get("content-type", "image/webp").split(";")[0]
            source_b64 = base64.b64encode(source.content).decode()

            out: list[SceneImage] = []
            for style in scene_styles:
                setting = _SCENE_PROMPTS.get(style, style)
                prompt = (
                    f"This is a photo of: {item_hint}. Recompose this EXACT product — same "
                    "shape, color, material, proportions, no alterations to the product "
                    f"itself — into a new scene: {setting}. Aspect ratio {aspect_ratio}. "
                    "Photorealistic, professional product photography quality."
                )
                resp = await client.post(
                    f"{self._base_url}/v1beta/models/{self._model}:generateContent",
                    params={"key": self._api_key},
                    json={
                        "contents": [
                            {
                                "role": "user",
                                "parts": [
                                    {"text": prompt},
                                    {
                                        "inline_data": {
                                            "mime_type": source_mime,
                                            "data": source_b64,
                                        }
                                    },
                                ],
                            }
                        ],
                        "generationConfig": {"responseModalities": ["IMAGE"]},
                    },
                )
                resp.raise_for_status()
                body = resp.json()
                image_part = next(
                    p
                    for p in body["candidates"][0]["content"]["parts"]
                    if "inlineData" in p or "inline_data" in p
                )
                inline = image_part.get("inlineData") or image_part.get("inline_data")
                image_bytes = base64.b64decode(inline["data"])
                mime = inline.get("mimeType") or inline.get("mime_type") or "image/png"
                ext = ".jpg" if "jpeg" in mime else ".png"

                key = generated_scene_object_key(style, suffix=ext)
                url = self._storage.upload_bytes(key=key, data=image_bytes, content_type=mime)
                label = SCENE_LABELS.get(style, style)
                digest = hashlib.sha1(f"{style}:{source_image_url}".encode()).hexdigest()[:16]

                out.append(
                    SceneImage(
                        scene_style=style,
                        scene_label=label,
                        url=url,
                        thumbnail_url=url,
                        provenance={
                            "generator": "gemini",
                            "model": self._model,
                            "timestamp": datetime.now(timezone.utc)
                            .isoformat()
                            .replace("+00:00", "Z"),
                            "parameters": {
                                "sceneLabel": label,
                                "sceneStyle": style,
                                "aspectRatio": aspect_ratio,
                                "itemHint": item_hint,
                            },
                            "signature": f"gemini-{digest}",
                        },
                    )
                )
            return out


__all__ = ["GeminiSceneImageGenerator"]
