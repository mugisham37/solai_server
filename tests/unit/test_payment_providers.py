"""Unit tests for live payment provider adapters and routing — HTTP mocked."""

from __future__ import annotations

import base64
import hashlib
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.settings import Settings
from app.payments.providers.flutterwave import FlutterwaveProvider
from app.payments.providers.pawapay import PawaPayProvider
from app.payments.routing import RoutingPaymentProvider
from app.schemas.payout import NameEnquiryInput


def _settings(**overrides) -> Settings:
    defaults = {
        "app_secret_key": "dev-secret-key-please-change-1234567890",
        "pawapay_api_token": "test-pawapay-token",
        "flutterwave_secret_key": "test-flw-key",
        "flutterwave_webhook_secret_hash": "test-hash",
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _resp(json_body: dict, status_code: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_body
    resp.raise_for_status = MagicMock()
    return resp


@pytest.mark.asyncio
async def test_pawapay_name_enquiry_success() -> None:
    payload = {"correspondent": "MTN_MOMO_RWA", "holderName": "U. AMARA"}
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=_resp(payload))):
        provider = PawaPayProvider(_settings())
        result = await provider.name_enquiry(
            NameEnquiryInput(
                countryCode="RW",
                currency="RWF",
                destinationKind="wallet",
                walletMode="same",
                phoneE164="+250788123456",
                detectedNetworkId="mtn",
            )
        )
    assert result.holderName == "U. AMARA"
    assert result.railLabel == "MTN Mobile Money"


@pytest.mark.asyncio
async def test_pawapay_name_enquiry_no_holder_name_raises() -> None:
    payload = {"correspondent": "MTN_MOMO_RWA"}
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=_resp(payload))):
        provider = PawaPayProvider(_settings())
        with pytest.raises(RuntimeError, match="did not return a holder name"):
            await provider.name_enquiry(
                NameEnquiryInput(
                    countryCode="RW",
                    currency="RWF",
                    destinationKind="wallet",
                    walletMode="same",
                    phoneE164="+250788123456",
                    detectedNetworkId="mtn",
                )
            )


@pytest.mark.asyncio
async def test_pawapay_rejects_bank_destination() -> None:
    provider = PawaPayProvider(_settings())
    with pytest.raises(RuntimeError, match="does not support bank"):
        await provider.name_enquiry(
            NameEnquiryInput(
                countryCode="RW",
                currency="RWF",
                destinationKind="bank",
                walletMode="same",
                phoneE164="+250788123456",
                bankId="044",
                accountNumber="0690000034",
            )
        )


def test_pawapay_webhook_digest_verification() -> None:
    provider = PawaPayProvider(_settings())
    payload = b'{"depositId":"abc","status":"COMPLETED","amount":"10.00","currency":"RWF"}'
    digest = base64.b64encode(hashlib.sha256(payload).digest()).decode()
    headers = {"content-digest": f"sha-256=:{digest}:"}
    assert provider.verify_webhook_digest(payload, headers) is True
    assert provider.verify_webhook_digest(payload, {"content-digest": "sha-256=:bad:"}) is False


@pytest.mark.asyncio
async def test_flutterwave_name_enquiry_success() -> None:
    payload = {
        "status": "success",
        "data": {"account_number": "0690000034", "account_name": "John Doe"},
    }
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=_resp(payload))):
        provider = FlutterwaveProvider(_settings())
        result = await provider.name_enquiry(
            NameEnquiryInput(
                countryCode="RW",
                currency="RWF",
                destinationKind="bank",
                walletMode="same",
                phoneE164="+250788123456",
                bankId="044",
                accountNumber="0690000034",
            )
        )
    assert result.holderName == "John Doe"
    assert result.maskedDestination == "****0034"


@pytest.mark.asyncio
async def test_flutterwave_rejects_non_bank_destination() -> None:
    provider = FlutterwaveProvider(_settings())
    with pytest.raises(RuntimeError, match="only resolves bank"):
        await provider.name_enquiry(
            NameEnquiryInput(
                countryCode="RW",
                currency="RWF",
                destinationKind="wallet",
                walletMode="same",
                phoneE164="+250788123456",
            )
        )


def test_flutterwave_webhook_signature_verification() -> None:
    provider = FlutterwaveProvider(_settings())
    assert provider.verify_webhook_signature({"verif-hash": "test-hash"}) is True
    assert provider.verify_webhook_signature({"verif-hash": "wrong"}) is False
    assert provider.verify_webhook_signature({}) is False


@pytest.mark.asyncio
async def test_routing_dispatches_bank_to_flutterwave_and_wallet_to_pawapay() -> None:
    router = RoutingPaymentProvider(_settings())

    async def fake_flw_enquiry(destination):
        from app.schemas.payout import HolderInfo

        return HolderInfo(holderName="Bank Holder", maskedDestination="****1234", railLabel="Bank")

    async def fake_pawapay_enquiry(destination):
        from app.schemas.payout import HolderInfo

        return HolderInfo(
            holderName="Wallet Holder", maskedDestination="+*** *** *456", railLabel="MTN"
        )

    router._flutterwave.name_enquiry = fake_flw_enquiry  # type: ignore[method-assign]
    router._pawapay.name_enquiry = fake_pawapay_enquiry  # type: ignore[method-assign]

    bank_result = await router.name_enquiry(
        NameEnquiryInput(
            countryCode="RW", currency="RWF", destinationKind="bank", walletMode="same",
            phoneE164="+250788123456", bankId="044", accountNumber="0690000034",
        )
    )
    wallet_result = await router.name_enquiry(
        NameEnquiryInput(
            countryCode="RW", currency="RWF", destinationKind="wallet", walletMode="same",
            phoneE164="+250788123456",
        )
    )
    assert bank_result.holderName == "Bank Holder"
    assert wallet_result.holderName == "Wallet Holder"


@pytest.mark.asyncio
async def test_routing_webhook_falls_back_to_fake_signing_scheme() -> None:
    router = RoutingPaymentProvider(_settings(payment_webhook_secret="test-secret"))
    payload = json.dumps({"kind": "collection.succeeded", "providerRef": "ref1"}).encode()
    sig = router.sign_webhook(payload)
    event = await router.handle_webhook(payload, {"X-Solai-Signature": sig})
    assert event.providerRef == "ref1"


@pytest.mark.asyncio
async def test_routing_collections_delegate_to_fake() -> None:
    router = RoutingPaymentProvider(_settings())
    result = await router.initiate_collection(
        session_id="s1", amount_minor=1000, currency="RWF", phone="+250788123456", rail="mtn-momo"
    )
    assert result.status == "pending"


# --- Live pawaPay collections/disbursement (§7.2) ---------------------------
#
# Sandbox test MSISDNs from docs.pawapay.io/v2/docs/test_numbers (Rwanda
# section, as of 2026-08-15) — deterministic outcomes, not invented numbers.
RWANDA_MTN_COMPLETED = "250783456789"
RWANDA_MTN_SUBMITTED = "250783456129"


@pytest.mark.asyncio
async def test_pawapay_initiate_collection_success() -> None:
    payload = {"depositId": "ignored-by-us", "status": "ACCEPTED", "created": "2026-08-15T00:00Z"}
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=_resp(payload))):
        provider = PawaPayProvider(_settings())
        result = await provider.initiate_collection(
            session_id="checkout-session-1",
            amount_minor=250000,
            currency="RWF",
            phone=f"+{RWANDA_MTN_COMPLETED}",
            rail="mtn",
        )
    assert result.status == "pending"
    assert result.promptPhone == RWANDA_MTN_COMPLETED
    # A stable, UUID-formatted depositId derived from session_id — not a
    # random one — is what makes a retried call idempotent.
    assert len(result.providerRef) == 36


@pytest.mark.asyncio
async def test_pawapay_initiate_collection_rejected() -> None:
    payload = {
        "depositId": None,
        "status": "REJECTED",
        "failureReason": {"failureCode": "PAYMENT_NOT_APPROVED", "failureMessage": "declined"},
    }
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=_resp(payload))):
        provider = PawaPayProvider(_settings())
        result = await provider.initiate_collection(
            session_id="checkout-session-2",
            amount_minor=250000,
            currency="RWF",
            phone=f"+{RWANDA_MTN_SUBMITTED}",
            rail="mtn",
        )
    assert result.status == "failed"


@pytest.mark.asyncio
async def test_pawapay_initiate_collection_idempotent_deposit_id() -> None:
    """The same checkout session retried (e.g. after a client-side timeout)
    must produce the same depositId, or pawaPay has no way to recognise it
    as a duplicate instead of a second real charge."""
    payload = {"depositId": "x", "status": "ACCEPTED", "created": "2026-08-15T00:00:00Z"}
    sent_bodies: list[dict] = []

    async def _capture(
        self: object,
        url: str,
        *,
        headers: dict | None = None,
        json: dict | None = None,
        **kwargs: object,
    ) -> MagicMock:
        assert json is not None
        sent_bodies.append(json)
        return _resp(payload)

    with patch("httpx.AsyncClient.post", new=_capture):
        provider = PawaPayProvider(_settings())
        await provider.initiate_collection(
            session_id="same-session",
            amount_minor=100000,
            currency="RWF",
            phone=f"+{RWANDA_MTN_COMPLETED}",
            rail="mtn",
        )
        await provider.initiate_collection(
            session_id="same-session",
            amount_minor=100000,
            currency="RWF",
            phone=f"+{RWANDA_MTN_COMPLETED}",
            rail="mtn",
        )
    assert len(sent_bodies) == 2
    assert sent_bodies[0]["depositId"] == sent_bodies[1]["depositId"]

    # A different session must not collide with it.
    with patch("httpx.AsyncClient.post", new=_capture):
        await provider.initiate_collection(
            session_id="different-session",
            amount_minor=100000,
            currency="RWF",
            phone=f"+{RWANDA_MTN_COMPLETED}",
            rail="mtn",
        )
    assert sent_bodies[2]["depositId"] != sent_bodies[0]["depositId"]


@pytest.mark.asyncio
async def test_pawapay_get_collection_status_completed() -> None:
    payload = {
        "status": "FOUND",
        "data": {"status": "COMPLETED", "amount": "2500.00", "currency": "RWF"},
    }
    with patch("httpx.AsyncClient.get", new=AsyncMock(return_value=_resp(payload))):
        provider = PawaPayProvider(_settings())
        result = await provider.get_collection_status("some-deposit-id")
    assert result.status == "succeeded"
    assert result.amountMinor == 250000


@pytest.mark.asyncio
async def test_pawapay_get_collection_status_not_found() -> None:
    payload = {"status": "NOT_FOUND"}
    with patch("httpx.AsyncClient.get", new=AsyncMock(return_value=_resp(payload))):
        provider = PawaPayProvider(_settings())
        result = await provider.get_collection_status("unknown-deposit-id")
    assert result.status == "failed"


@pytest.mark.asyncio
async def test_pawapay_unsupported_currency_raises() -> None:
    provider = PawaPayProvider(_settings())
    with pytest.raises(RuntimeError, match="No pawaPay country mapping"):
        await provider.initiate_collection(
            session_id="s1", amount_minor=1000, currency="XOF", phone="+22951345789", rail="mtn"
        )


@pytest.mark.asyncio
async def test_pawapay_initiate_disbursement_raises_no_real_phone() -> None:
    from app.schemas.payout import StoredPayoutDestination

    provider = PawaPayProvider(_settings())
    destination = StoredPayoutDestination(
        rail="mtn-momo",
        maskedIdentifier="+*** *** *789",
        verifiedHolderName="U. AMARA",
        verifiedAt="2026-08-15T00:00:00Z",
    )
    with pytest.raises(RuntimeError, match="needs a real recipient phone"):
        await provider.initiate_disbursement(
            payout_id="payout-1", amount_minor=100000, currency="RWF", destination=destination
        )


@pytest.mark.asyncio
async def test_routing_live_mode_routes_collections_to_pawapay() -> None:
    router = RoutingPaymentProvider(_settings(payment_provider_mode="live"))
    payload = {"depositId": "x", "status": "ACCEPTED", "created": "2026-08-15T00:00:00Z"}
    with patch("httpx.AsyncClient.post", new=AsyncMock(return_value=_resp(payload))):
        result = await router.initiate_collection(
            session_id="s1",
            amount_minor=100000,
            currency="RWF",
            phone=f"+{RWANDA_MTN_COMPLETED}",
            rail="mtn",
        )
    assert result.status == "pending"
    assert len(result.providerRef) == 36  # a real depositId, not "fake_col_..."


@pytest.mark.asyncio
async def test_routing_fake_mode_still_default_for_collections() -> None:
    """payment_provider_mode defaults to "fake" — this round doesn't flip
    any environment to live (SOLAI_INTEGRATION_BUILD_PROMPT.md §3)."""
    router = RoutingPaymentProvider(_settings())
    result = await router.initiate_collection(
        session_id="s1", amount_minor=100000, currency="RWF", phone="+250783456789", rail="mtn"
    )
    assert result.providerRef.startswith("fake_col_")
