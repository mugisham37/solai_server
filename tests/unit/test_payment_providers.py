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
