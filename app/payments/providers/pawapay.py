"""pawaPay — mobile-money specialist (MTN/Airtel across RW/UG/KE/TZ).

name_enquiry uses pawaPay's v1 predict-correspondent endpoint (see its own
docstring for why). initiate_collection / get_collection_status /
initiate_disbursement below use the v2 Merchant API (/v2/deposits,
/v2/payouts) per docs.pawapay.io/v2/api-reference/ as of 2026-08-15 —
re-verify against that same URL before deploying to production, same
discipline as every other vendor id/path in this codebase; pawaPay's API
surface has moved versions before and can again.

Important, deliberately-documented limitation: pawaPay's public Merchant
API does not expose a standalone KYC "who owns this account" name lookup
separate from an actual transaction — predict-correspondent resolves which
mobile network operator serves a phone number, not the registered holder's
name. This adapter is honest about that: it raises rather than fabricating
a holder name pawaPay's API does not actually provide.

initiate_disbursement has the same kind of gap for a different reason:
StoredPayoutDestination (what solai_server persists for a shop's payout
destination) only stores a masked display identifier
(e.g. "+*** *** *099"), never the raw MSISDN — by design, not oversight,
since nothing before this needed to actually move money to it. pawaPay's
payout call needs the real phone number, which this payload structurally
cannot provide, so this method raises rather than sending a masked string
(or worse, guessing) to a live money-movement API. Extending the stored-
destination shape to carry a raw phone is a real, bounded follow-up, but
is a frontend + schema + persisted-data change outside this round's scope
(SOLAI_INTEGRATION_BUILD_PROMPT.md §7.2 scopes this file and sandbox test
config only) and a data-minimization call (do we want to persist a seller's
raw MSISDN at rest at all?) worth the project owner's explicit sign-off
rather than a silent default. Not a regression either way: nothing in this
codebase calls initiate_disbursement yet (release_order only records a
PayoutRow today — see app/services/dashboard.py) — the buyer-checkout
collection path is what's live-critical this round.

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
import uuid

import httpx

from app.core.settings import Settings
from app.payments.types import (
    CollectionResult,
    CollectionStatusResult,
    DisbursementResult,
    ProviderEvent,
)
from app.schemas.payout import HolderInfo, NameEnquiryInput, StoredPayoutDestination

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

# The 4 countries this build supports each use one currency, so currency is
# a reliable stand-in for country here — initiate_collection only receives
# a currency, not a country code.
_CURRENCY_TO_COUNTRY = {"RWF": "RW", "UGX": "UG", "KES": "KE", "TZS": "TZ"}

# pawaPay's docs describe depositId/payoutId as "UUID v4 based" and check
# them for uniqueness/duplicate-detection, not (as far as this build could
# verify without sandbox access) the version nibble specifically. Deriving
# it from an id that's already stable per attempt (checkout session id /
# payout id) — rather than randomizing fresh each call — is what makes a
# retried call hit pawaPay's own DUPLICATE_IGNORED path instead of double-
# spending. Re-verify this assumption against a real sandbox call before
# going live (see module docstring — this file is sandbox-tested, not
# live-verified, pending the project owner's pawaPay credentials).
_UUID_NAMESPACE = uuid.UUID("6b9c9a54-9f2e-4b8f-9a3a-9b1f5f5d6e2a")


def _stable_uuid(*parts: str) -> str:
    return str(uuid.uuid5(_UUID_NAMESPACE, ":".join(parts)))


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

    def _correspondent(self, currency: str, rail: str) -> str:
        country = _CURRENCY_TO_COUNTRY.get(currency)
        if country is None:
            raise RuntimeError(f"No pawaPay country mapping for currency {currency!r}")
        correspondent = _CORRESPONDENTS.get((country, rail))
        if correspondent is None:
            raise RuntimeError(f"No pawaPay correspondent mapping for {country}/{rail}")
        return correspondent

    async def initiate_collection(
        self,
        *,
        session_id: str,
        amount_minor: int,
        currency: str,
        phone: str,
        rail: str,
    ) -> CollectionResult:
        if not self._token:
            raise RuntimeError("pawapay_api_token is not configured")
        correspondent = self._correspondent(currency, rail)
        deposit_id = _stable_uuid("solai-collection", session_id)
        digits = phone.lstrip("+")

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                f"{self._base_url}/v2/deposits",
                headers={"Authorization": f"Bearer {self._token}"},
                json={
                    "depositId": deposit_id,
                    "payer": {
                        "type": "MMO",
                        "accountDetails": {"phoneNumber": digits, "provider": correspondent},
                    },
                    "amount": f"{amount_minor / 100:.2f}",
                    "currency": currency,
                    "clientReferenceId": session_id,
                },
            )
            resp.raise_for_status()
            body = resp.json()

        # ACCEPTED/DUPLICATE_IGNORED both mean "in flight, ask again later" —
        # DUPLICATE_IGNORED specifically means this depositId already exists
        # from an earlier attempt, which get_collection_status resolves.
        status_map = {"ACCEPTED": "pending", "DUPLICATE_IGNORED": "pending", "REJECTED": "failed"}
        status = status_map.get(str(body.get("status", "")), "failed")
        return CollectionResult(providerRef=deposit_id, status=status, promptPhone=digits)

    async def get_collection_status(self, provider_ref: str) -> CollectionStatusResult:
        if not self._token:
            raise RuntimeError("pawapay_api_token is not configured")
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.get(
                f"{self._base_url}/v2/deposits/{provider_ref}",
                headers={"Authorization": f"Bearer {self._token}"},
            )
            resp.raise_for_status()
            body = resp.json()

        if body.get("status") != "FOUND":
            return CollectionStatusResult(providerRef=provider_ref, status="failed")
        data = body.get("data") or {}
        status_map = {
            "ACCEPTED": "pending",
            "PROCESSING": "pending",
            "IN_RECONCILIATION": "pending",
            "COMPLETED": "succeeded",
            "FAILED": "failed",
        }
        status = status_map.get(str(data.get("status", "")), "failed")
        amount_minor = int(round(float(data["amount"]) * 100)) if data.get("amount") else None
        return CollectionStatusResult(
            providerRef=provider_ref,
            status=status,
            amountMinor=amount_minor,
            currency=data.get("currency"),
        )

    async def initiate_disbursement(
        self,
        *,
        payout_id: str,
        amount_minor: int,
        currency: str,
        destination: StoredPayoutDestination,
    ) -> DisbursementResult:
        # See module docstring: StoredPayoutDestination never carries the raw
        # MSISDN pawaPay's payout call needs, by design, and nothing calls
        # this method yet — honest failure over a masked/garbage phone
        # number sent to a real money-movement API.
        raise RuntimeError(
            "PawaPayProvider.initiate_disbursement needs a real recipient phone "
            "number; StoredPayoutDestination only stores a masked display "
            "identifier. Extending that data model is a deliberate follow-up, "
            "not implemented in this round — see this file's module docstring."
        )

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
