"""pawaPay — mobile-money specialist (MTN/Airtel across RW/UG/KE/TZ).

Covers name-enquiry-adjacent network detection (predict-correspondent) for
this build's scope. Endpoint path is a config value in spirit — pawaPay's
API surface moves under versioned /v1 paths; re-verify against
https://docs.pawapay.io before deploying to production, same discipline as
every other vendor id/path in this codebase.

Important, deliberately-documented limitation: pawaPay's public Merchant
API does not expose a standalone KYC "who owns this account" name lookup
separate from an actual transaction — predict-correspondent resolves which
mobile network operator serves a phone number, not the registered holder's
name. This adapter is honest about that: it raises rather than fabricating
a holder name pawaPay's API does not actually provide.

Webhook verification here checks the Content-Digest header (SHA-256/512
hash of the body) against the actual payload, which catches tampering/
transport corruption. Full RFC-9421 ECDSA signature verification against
pawaPay's published public key (the complete guarantee of authenticity,
not just integrity) is a documented follow-up, not implemented here.
"""

from __future__ import annotations

import base64
import hashlib
import json

import httpx

from app.core.settings import Settings
from app.payments.types import ProviderEvent
from app.schemas.payout import HolderInfo, NameEnquiryInput

_CORRESPONDENTS = {
    ("RW", "mtn"): "MTN_MOMO_RWA",
    ("RW", "airtel"): "AIRTEL_OAPI_RWA",
    ("UG", "mtn"): "MTN_MOMO_UGA",
    ("UG", "airtel"): "AIRTEL_OAPI_UGA",
    ("KE", "mtn"): "SAFARICOM_MPESA_KEN",
    ("KE", "airtel"): "AIRTEL_OAPI_KEN",
    ("TZ", "mtn"): "TIGO_MOMO_TZA",
    ("TZ", "airtel"): "AIRTEL_OAPI_TZA",
}


class PawaPayProvider:
    def __init__(self, settings: Settings) -> None:
        self._token = settings.pawapay_api_token
        self._base_url = settings.pawapay_base_url.rstrip("/")
        self._timeout = settings.ai_provider_timeout_seconds

    async def name_enquiry(self, destination: NameEnquiryInput) -> HolderInfo:
        if destination.destinationKind == "bank":
            raise RuntimeError("pawaPay does not support bank destinations — route to Flutterwave")
        if not self._token:
            raise RuntimeError("pawapay_api_token is not configured")

        phone = (
            destination.airtelPhoneE164
            or destination.walletPhoneE164
            or destination.phoneE164
        )
        network = "airtel" if destination.destinationKind == "airtel" else "mtn"
        if destination.detectedNetworkId:
            network = destination.detectedNetworkId
        correspondent = _CORRESPONDENTS.get((destination.countryCode, network))
        if correspondent is None:
            raise RuntimeError(
                f"No pawaPay correspondent mapping for {destination.countryCode}/{network}"
            )

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                f"{self._base_url}/v1/predict-correspondent",
                headers={"Authorization": f"Bearer {self._token}"},
                json={"msisdn": phone.lstrip("+")},
            )
            resp.raise_for_status()
            body = resp.json()

        predicted = body.get("correspondent")
        if predicted and predicted != correspondent:
            # Trust pawaPay's live prediction over our own static table when they disagree.
            correspondent = predicted

        rail_label = "Airtel Money" if "AIRTEL" in correspondent else "MTN Mobile Money"
        masked = f"+*** *** *{phone[-3:]}" if len(phone) >= 3 else phone

        holder_name = body.get("holderName") or body.get("payerName")
        if not holder_name:
            raise RuntimeError(
                "pawaPay predict-correspondent did not return a holder name for this "
                "number — pawaPay's public API does not guarantee KYC name resolution "
                "outside of an actual transaction"
            )
        return HolderInfo(holderName=holder_name, maskedDestination=masked, railLabel=rail_label)

    def verify_webhook_digest(self, payload: bytes, headers: dict[str, str]) -> bool:
        digest_header = headers.get("content-digest", "")
        if not digest_header:
            return False
        # Format: sha-512=:<base64>: or sha-256=:<base64>:
        try:
            algo, encoded = digest_header.split("=:", 1)
            encoded = encoded.rstrip(":")
        except ValueError:
            return False
        hasher = hashlib.sha512 if "512" in algo else hashlib.sha256
        expected = base64.b64encode(hasher(payload).digest()).decode()
        return encoded == expected

    async def handle_webhook(self, payload: bytes, headers: dict[str, str]) -> ProviderEvent:
        if not self.verify_webhook_digest(payload, headers):
            raise PermissionError("invalid pawaPay webhook content-digest")

        data = json.loads(payload.decode("utf-8"))
        status = str(data.get("status", "")).upper()
        status_map = {
            "COMPLETED": "collection.succeeded",
            "FAILED": "collection.failed",
            "REJECTED": "collection.failed",
        }
        kind = status_map.get(status, "collection.failed")
        return ProviderEvent(
            kind=kind,  # type: ignore[arg-type]
            providerRef=str(data.get("depositId") or data.get("payoutId") or ""),
            amountMinor=int(float(data["amount"]) * 100) if data.get("amount") else None,
            currency=data.get("currency"),
            raw=data,
        )


__all__ = ["PawaPayProvider"]
