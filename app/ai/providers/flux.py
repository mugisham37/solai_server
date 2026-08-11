"""Flux Kontext (Black Forest Labs) — scene generation fallback.

Deliberately a different vendor from the Gemini primary (app.ai.providers.
gemini_image), not just a different tier within the same vendor, since
scene generation sits directly in the middle of the seller's live progress
bar — a single-vendor outage here fully blocks the core product loop, and
vendor diversity is the mitigation (build prompt §6.2). Validated on its own
published benchmark (KontextBench) specifically for background replacement
and product-consistency-across-environments.

BFL's API is asynchronous: submit a generation request, poll the returned
URL until the job is ready, then download the result. Model id / base URL
are config values — re-verify against https://docs.bfl.ml before deploy.
"""

from __future__ import annotations

import asyncio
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

_POLL_INTERVAL_SECONDS = 1.0
_POLL_TIMEOUT_SECONDS = 60.0


class FluxSceneImageGenerator:
    def __init__(self, settings: Settings) -> None:
        self._api_key = settings.flux_api_key
        self._model = settings.flux_model
        self._base_url = settings.flux_base_url.rstrip("/")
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
            raise RuntimeError("flux_api_key is not configured")

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            source = await client.get(source_image_url)
            source.raise_for_status()
            source_b64 = base64.b64encode(source.content).decode()

            out: list[SceneImage] = []
            for style in scene_styles:
                setting = _SCENE_PROMPTS.get(style, style)
                prompt = (
                    f"This exact product ({item_hint}), unchanged in shape/color/material, "
                    f"recomposed into a new scene: {setting}. Photorealistic product photo."
                )
                submit = await client.post(
                    f"{self._base_url}/{self._model}",
                    headers={"x-key": self._api_key},
                    json={
                        "prompt": prompt,
                        "input_image": source_b64,
                        "aspect_ratio": aspect_ratio,
                    },
                )
                submit.raise_for_status()
                job = submit.json()
                polling_url = job["polling_url"]

                result = await self._poll(client, polling_url)
                sample_url = result["result"]["sample"]
                image = await client.get(sample_url)
                image.raise_for_status()
                mime = image.headers.get("content-type", "image/jpeg").split(";")[0]
                ext = ".png" if "png" in mime else ".jpg"

                key = generated_scene_object_key(style, suffix=ext)
                url = self._storage.upload_bytes(
                    key=key, data=image.content, content_type=mime
                )
                label = SCENE_LABELS.get(style, style)
                digest = hashlib.sha1(f"{style}:{source_image_url}".encode()).hexdigest()[:16]

                out.append(
                    SceneImage(
                        scene_style=style,
                        scene_label=label,
                        url=url,
                        thumbnail_url=url,
                        provenance={
                            "generator": "flux-kontext",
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
                            "signature": f"flux-{digest}",
                        },
                    )
                )
            return out

    async def _poll(self, client: httpx.AsyncClient, polling_url: str) -> dict:
        elapsed = 0.0
        while elapsed < _POLL_TIMEOUT_SECONDS:
            resp = await client.get(polling_url, headers={"x-key": self._api_key})
            resp.raise_for_status()
            body = resp.json()
            status = body.get("status")
            if status == "Ready":
                return body
            if status in {"Error", "Content Moderated", "Request Moderated"}:
                raise RuntimeError(f"Flux generation failed: {status}")
            await asyncio.sleep(_POLL_INTERVAL_SECONDS)
            elapsed += _POLL_INTERVAL_SECONDS
        raise TimeoutError("Flux generation did not complete in time")


__all__ = ["FluxSceneImageGenerator"]
