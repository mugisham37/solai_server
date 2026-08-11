"""Digital Umuganda — self-hosted Kinyarwanda MT (primary translator).

Digital Umuganda (Kigali) publishes open-weight EN<->RW models on Hugging
Face under the `DigitalUmuganda/` namespace, trained via the "MT Rwanda"
project with CLEAR Global on a large EN-RW parallel corpus. They do not
publish a hosted, per-call API — this client targets a self-hosted
deployment (a Hugging Face Inference Endpoint, or a self-hosted TGI /
text-generation-inference container running one of their published models),
which the operator must provision and point `digital_umuganda_endpoint` at.

This is a deliberate infra decision to flag, not assume: leaving
`digital_umuganda_endpoint` unset makes this provider raise immediately, so
the translator chain falls through to Google Translate (a real, currently-
supported fallback for `rw`) without blocking the pipeline.
"""

from __future__ import annotations

import httpx

from app.core.settings import Settings


class DigitalUmugandaTranslator:
    def __init__(self, settings: Settings) -> None:
        self._endpoint = settings.digital_umuganda_endpoint.rstrip("/")
        self._api_key = settings.digital_umuganda_api_key
        self._timeout = settings.ai_provider_timeout_seconds

    async def translate_en_to_rw(self, text: str) -> str:
        if not self._endpoint:
            raise RuntimeError(
                "digital_umuganda_endpoint is not configured — provision a self-hosted "
                "or Hugging Face Inference Endpoint deployment of a DigitalUmuganda/ "
                "EN-RW model before enabling this provider."
            )
        headers = {}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                self._endpoint,
                headers=headers,
                json={"inputs": text},
            )
            resp.raise_for_status()
            body = resp.json()

        # Standard Hugging Face Inference response shapes — translation and
        # seq2seq text-generation pipelines differ slightly in key naming.
        if isinstance(body, list) and body:
            first = body[0]
            if isinstance(first, dict):
                for key in ("translation_text", "generated_text"):
                    if key in first:
                        return str(first[key]).strip()
        if isinstance(body, dict):
            for key in ("translation_text", "generated_text"):
                if key in body:
                    return str(body[key]).strip()
        raise RuntimeError(f"Unexpected Digital Umuganda response shape: {body!r}")


__all__ = ["DigitalUmugandaTranslator"]
