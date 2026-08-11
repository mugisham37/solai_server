"""Gemini text embeddings — for nearest-K price-comparable retrieval only.

Not part of the AIProviders capability chain (app/ai/registry.py): this is
a single-provider, best-effort utility used directly by the price-retrieval
path (app/services/generation.py's _suggest_price and the publish job's
comp-indexing step), not one of the seller-facing generation stages. A
failed/unconfigured embed() call degrades gracefully to the existing
Phase-0 baseline-only price suggestion — never blocks generation or
publishing.

Multilingual coverage matters here specifically because the listing corpus
is EN+RW mixed (build prompt §6.4) — Gemini's embedding models advertise
broad multilingual support, consistent with the vendor already used for
vision/scenes elsewhere in this codebase.
"""

from __future__ import annotations

import httpx

from app.core.settings import Settings


class GeminiEmbedder:
    def __init__(self, settings: Settings) -> None:
        self._api_key = settings.gemini_api_key
        self._model = settings.gemini_embedding_model
        self._base_url = settings.gemini_base_url.rstrip("/")
        self._timeout = settings.ai_provider_timeout_seconds

    async def embed(self, text: str) -> list[float] | None:
        if not self._api_key or not text.strip():
            return None
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(
                    f"{self._base_url}/v1beta/models/{self._model}:embedContent",
                    params={"key": self._api_key},
                    json={
                        "model": f"models/{self._model}",
                        "content": {"parts": [{"text": text}]},
                    },
                )
                resp.raise_for_status()
                body = resp.json()
            return list(body["embedding"]["values"])
        except Exception:  # noqa: BLE001 — best-effort, never blocks the caller
            return None


__all__ = ["GeminiEmbedder"]
