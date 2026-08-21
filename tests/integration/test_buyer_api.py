"""Buyer purchase path integration tests."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
from collections.abc import AsyncIterator
from datetime import datetime, timezone

import pytest
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis

# Common env defaults come from tests/conftest.py, imported before this
# module. Only this file's own REDIS_URL and PAYMENT_WEBHOOK_SECRET are set
# here.
os.environ.setdefault("REDIS_URL", "redis://localhost:6380/15")
os.environ.setdefault("PAYMENT_WEBHOOK_SECRET", "fake-webhook-secret")

from app.core.db import dispose_db, init_db
from app.core.settings import get_settings
from app.otp.fake import DEV_OTP_CODE
from app.payments.provider import get_payment_provider

get_settings.cache_clear()
get_payment_provider.cache_clear()

from app.main import create_app  # noqa: E402


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    get_settings.cache_clear()
    get_payment_provider.cache_clear()
    settings = get_settings()
    init_db(settings)
    app = create_app()
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    app.state.redis = redis
    app.state.settings = settings
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac
    finally:
        await redis.aclose()
        await dispose_db()


async def _published_shop(client: AsyncClient, *, with_photo: bool = True) -> dict[str, str]:
    phone = f"+250788{secrets.randbelow(10_000_000):07d}"
    create = await client.post("/v1/draft")
    draft_id = create.json()["draftId"]
    draft_token = create.headers["X-Solai-Draft-Token"]
    headers = {"X-Solai-Draft-Token": draft_token}

    # This helper never runs generation, so the skeleton draft's `original`
    # is still the `data:image/svg` placeholder — which now makes the
    # resulting product unpurchasable (§10: description-only listings block
    # checkout until a real photo exists). Give it a real-looking URL so
    # every test using this fixture still represents a normal, buyable
    # listing unless a test deliberately wants the description-only case.
    if with_photo:
        current = (await client.get(f"/v1/draft/{draft_id}", headers=headers)).json()["draft"]
        current["images"]["original"]["url"] = f"https://cdn.example.com/{draft_id}.jpg"
        current["images"]["original"]["thumbnailUrl"] = (
            f"https://cdn.example.com/{draft_id}-thumb.jpg"
        )
        await client.put(f"/v1/draft/{draft_id}", headers=headers, json={"draft": current})

    await client.post("/v1/payout/otp/send", json={"phoneE164": phone, "channel": "sms"})
    await client.post(
        "/v1/payout/otp/verify",
        json={"phoneE164": phone, "code": DEV_OTP_CODE},
    )
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    account = await client.post(
        "/v1/payout/account",
        headers=headers,
        json={
            "draftId": draft_id,
            "phoneE164": phone,
            "shopName": f"Buyer Shop {secrets.token_hex(2)}",
            "destination": {
                "rail": "mtn-momo",
                "maskedIdentifier": "+*** *** *111",
                "verifiedHolderName": "U. TEST",
                "verifiedAt": now,
            },
            "consentVersion": "2026-08-01",
            "idempotencyKey": f"buyer-{draft_id}",
        },
    )
    assert account.json()["ok"] is True, account.text
    shop_session = account.headers["X-Solai-Shop-Session"]

    start = await client.post(f"/v1/publish/{draft_id}/start", headers=headers)
    status = start.json()
    for _ in range(40):
        if status["phase"] != "running":
            break
        await asyncio.sleep(0.25)
        status = (await client.get(f"/v1/publish/{draft_id}/status", headers=headers)).json()
    assert status["phase"] == "done", status
    slug = status["summary"]["shopSlug"]

    shop_headers = {"X-Solai-Shop-Session": shop_session}
    products = await client.get("/v1/dashboard/products", headers=shop_headers)
    assert products.status_code == 200
    product_id = products.json()[0]["id"]
    return {
        "slug": slug,
        "product_id": product_id,
        "shop_session": shop_session,
        "draft_token": draft_token,
    }


def _place_input(session_id: str, *, method: str = "cod") -> dict:
    return {
        "sessionId": session_id,
        "buyerName": "Jean-Paul K.",
        "buyerPhone": "788902771",
        "deliveryMode": "deliver",
        "areaId": "kimironko",
        "landmark": "Near the market",
        "paymentMethod": method,
        "payPhone": "788902771",
    }


@pytest.mark.asyncio
async def test_buyer_shop_and_cod_order_hits_dashboard(client: AsyncClient) -> None:
    ctx = await _published_shop(client)
    slug = ctx["slug"]
    product_id = ctx["product_id"]

    shop = await client.get(f"/v1/buyer/shops/{slug}")
    assert shop.status_code == 200, shop.text
    assert shop.json()["shop"]["slug"] == slug
    assert shop.json()["liveCount"] >= 1

    product = await client.get(f"/v1/buyer/shops/{slug}/products/{product_id}")
    assert product.status_code == 200
    assert product.json()["product"]["id"] == product_id

    checkout = await client.post(
        "/v1/buyer/checkout-sessions",
        json={
            "slug": slug,
            "productId": product_id,
            "variant": product.json()["product"]["variants"][0],
            "qty": 1,
            "areaId": "kimironko",
        },
    )
    assert checkout.json()["ok"] is True, checkout.text
    session_id = checkout.json()["sessionId"]

    page = await client.get(f"/v1/buyer/shops/{slug}/checkout/{session_id}")
    assert page.status_code == 200
    assert page.json()["session"]["id"] == session_id

    placed = await client.post(
        "/v1/buyer/orders/cod",
        json=_place_input(session_id, method="cod"),
    )
    assert placed.json()["ok"] is True, placed.text
    order_id = placed.json()["orderId"]

    order = await client.get(f"/v1/buyer/orders/{order_id}")
    assert order.status_code == 200
    assert order.json()["status"] == "held"
    assert order.json()["paymentMethod"] == "cod"

    # Seller dashboard sees the order
    dash = await client.get(
        "/v1/dashboard/orders",
        headers={"X-Solai-Shop-Session": ctx["shop_session"]},
    )
    assert dash.status_code == 200
    ids = [r["id"] for r in dash.json()["rows"]]
    assert order_id in ids
    assert dash.json()["counts"]["held"] >= 1


@pytest.mark.asyncio
async def test_description_only_listing_blocks_checkout(client: AsyncClient) -> None:
    """§10: a listing built without a real seller photo (descriptionOnly)
    may reach the seller's draft/live/share screens, but must not accept
    buyer orders until a real photo replaces the placeholder."""
    ctx = await _published_shop(client, with_photo=False)
    slug = ctx["slug"]
    product_id = ctx["product_id"]

    product = await client.get(f"/v1/buyer/shops/{slug}/products/{product_id}")
    assert product.status_code == 200
    assert product.json()["product"]["hasOriginalPhoto"] is False

    checkout = await client.post(
        "/v1/buyer/checkout-sessions",
        json={
            "slug": slug,
            "productId": product_id,
            "variant": product.json()["product"]["variants"][0],
            "qty": 1,
            "areaId": "kimironko",
        },
    )
    assert checkout.json() == {"ok": False, "reason": "oos"}, checkout.text


@pytest.mark.asyncio
async def test_buyer_momo_confirm_and_lifecycle(client: AsyncClient) -> None:
    ctx = await _published_shop(client)
    slug = ctx["slug"]
    product_id = ctx["product_id"]

    product = await client.get(f"/v1/buyer/shops/{slug}/products/{product_id}")
    variant = product.json()["product"]["variants"][0]
    checkout = await client.post(
        "/v1/buyer/checkout-sessions",
        json={
            "slug": slug,
            "productId": product_id,
            "variant": variant,
            "qty": 1,
            "areaId": "remera",
        },
    )
    session_id = checkout.json()["sessionId"]

    start = await client.post(
        "/v1/buyer/payments/momo/start",
        json=_place_input(session_id, method="mtn"),
    )
    assert start.json()["ok"] is True, start.text
    assert start.json()["promptPhone"]

    confirm = await client.post(
        "/v1/buyer/payments/confirm",
        json=_place_input(session_id, method="mtn"),
    )
    assert confirm.json()["ok"] is True, confirm.text
    order_id = confirm.json()["orderId"]

    collected = await client.post(f"/v1/buyer/orders/{order_id}/courier-collected")
    assert collected.json()["ok"] is True

    order = await client.get(f"/v1/buyer/orders/{order_id}")
    assert order.json()["status"] == "transit"

    received = await client.post(
        "/v1/buyer/orders/confirm-received",
        json={"orderId": order_id, "phoneLast4": "2771"},
    )
    assert received.json()["ok"] is True, received.text

    order = await client.get(f"/v1/buyer/orders/{order_id}")
    assert order.json()["status"] == "done"

    rated = await client.post(
        f"/v1/buyer/orders/{order_id}/rate",
        json={"rating": "good"},
    )
    assert rated.json()["ok"] is True

    # Dashboard shows paid
    dash_order = await client.get(
        f"/v1/dashboard/orders/{order_id}",
        headers={"X-Solai-Shop-Session": ctx["shop_session"]},
    )
    assert dash_order.json()["status"] == "paid"


@pytest.mark.asyncio
async def test_buyer_dispute_cancel_restock_webhook(client: AsyncClient) -> None:
    ctx = await _published_shop(client)
    slug = ctx["slug"]
    product_id = ctx["product_id"]

    product = await client.get(f"/v1/buyer/shops/{slug}/products/{product_id}")
    checkout = await client.post(
        "/v1/buyer/checkout-sessions",
        json={
            "slug": slug,
            "productId": product_id,
            "variant": product.json()["product"]["variants"][0],
            "qty": 1,
            "areaId": "kimironko",
        },
    )
    session_id = checkout.json()["sessionId"]
    placed = await client.post(
        "/v1/buyer/orders/cod",
        json=_place_input(session_id, method="cod"),
    )
    order_id = placed.json()["orderId"]

    before_money = await client.get(
        "/v1/dashboard/money", headers={"X-Solai-Shop-Session": ctx["shop_session"]}
    )

    problem = await client.post(
        "/v1/buyer/orders/report-problem",
        json={"orderId": order_id, "reason": "damaged"},
    )
    assert problem.json()["ok"] is True
    case_id = problem.json()["caseId"]
    assert case_id.startswith("D-")

    detail = await client.post(
        f"/v1/buyer/orders/{order_id}/dispute-detail",
        json={"detail": "Corner cracked"},
    )
    assert detail.json()["ok"] is True

    # report-problem is a real mutation (order moves to "problem"/"disputed")
    # but must not touch money — it stays held until a person reads it.
    after_money = await client.get(
        "/v1/dashboard/money", headers={"X-Solai-Shop-Session": ctx["shop_session"]}
    )
    assert after_money.json()["heldBalance"] == before_money.json()["heldBalance"]
    assert after_money.json()["payouts"] == before_money.json()["payouts"]
    dash_order = await client.get(
        "/v1/dashboard/orders",
        headers={"X-Solai-Shop-Session": ctx["shop_session"]},
    )
    assert dash_order.json()["counts"]["problem"] >= 1

    # Restock so a second COD can be placed, then cancel it
    dash_product = await client.get(
        f"/v1/dashboard/products/{product_id}",
        headers={"X-Solai-Shop-Session": ctx["shop_session"]},
    )
    assert dash_product.status_code == 200
    p = dash_product.json()
    restocked = await client.put(
        "/v1/dashboard/products",
        headers={"X-Solai-Shop-Session": ctx["shop_session"]},
        json={
            "id": product_id,
            "name": p["name"] or "Restocked item",
            "priceMinor": p["price"]["amountMinor"],
            "stock": 2,
            "description": p.get("description") or "",
            "onSale": True,
        },
    )
    assert restocked.json().get("ok") is True, restocked.text

    checkout2 = await client.post(
        "/v1/buyer/checkout-sessions",
        json={
            "slug": slug,
            "productId": product_id,
            "variant": product.json()["product"]["variants"][0],
            "qty": 1,
            "areaId": "pickup",
        },
    )
    assert checkout2.json()["ok"] is True, checkout2.text
    sid2 = checkout2.json()["sessionId"]
    placed2 = await client.post(
        "/v1/buyer/orders/cod",
        json={
            **_place_input(sid2, method="cod"),
            "deliveryMode": "pickup",
            "areaId": "pickup",
        },
    )
    oid2 = placed2.json()["orderId"]
    order2_total = (await client.get(f"/v1/buyer/orders/{oid2}")).json()["total"]["amountMinor"]

    before_cancel_money = await client.get(
        "/v1/dashboard/money", headers={"X-Solai-Shop-Session": ctx["shop_session"]}
    )
    cancel = await client.post(f"/v1/buyer/orders/{oid2}/cancel")
    assert cancel.json()["ok"] is True
    assert (await client.get(f"/v1/buyer/orders/{oid2}")).json()["status"] == "refunded"

    # A cancelled/refunded order must drop out of heldBalance (the money
    # actually left) — unlike the disputed order above, which stays counted.
    after_cancel_money = await client.get(
        "/v1/dashboard/money", headers={"X-Solai-Shop-Session": ctx["shop_session"]}
    )
    dropped = (
        before_cancel_money.json()["heldBalance"]["amountMinor"]
        - after_cancel_money.json()["heldBalance"]["amountMinor"]
    )
    assert dropped == order2_total

    restock = await client.post(
        "/v1/buyer/notify-restock",
        json={"slug": slug, "productId": product_id, "phoneDigits": "788123456"},
    )
    assert restock.json()["ok"] is True

    report = await client.post(
        "/v1/buyer/report-listing",
        json={"slug": slug, "productId": product_id, "reason": "misleading"},
    )
    assert report.json()["ok"] is True

    # Webhook signature verify
    provider = get_payment_provider()
    body = json.dumps({"kind": "collection.succeeded", "providerRef": "fake_col_deadbeef"}).encode()
    bad = await client.post(
        "/v1/webhooks/payments",
        content=body,
        headers={"Content-Type": "application/json", "X-Solai-Signature": "bad"},
    )
    assert bad.status_code == 401

    sig = provider.sign_webhook(body)
    ok = await client.post(
        "/v1/webhooks/payments",
        content=body,
        headers={"Content-Type": "application/json", "X-Solai-Signature": sig},
    )
    assert ok.status_code == 200
    assert ok.json()["ok"] is True


async def _set_stock(client: AsyncClient, shop_headers: dict, product_id: str, stock: int) -> None:
    current = await client.get(f"/v1/dashboard/products/{product_id}", headers=shop_headers)
    p = current.json()
    updated = await client.put(
        "/v1/dashboard/products",
        headers=shop_headers,
        json={
            "id": product_id,
            "name": p["name"] or "Race item",
            "priceMinor": p["price"]["amountMinor"],
            "stock": stock,
            "description": p.get("description") or "",
            "onSale": True,
        },
    )
    assert updated.json().get("ok") is True, updated.text


@pytest.mark.asyncio
async def test_oos_and_gone_states_against_real_data(client: AsyncClient) -> None:
    """The frontend's demo routes (`/amara/p/p2` OOS, `/amara/p/missing`
    gone) only exercise the mock adapter. Confirms the real equivalents —
    stock driven to 0 via the dashboard, and a genuinely deleted product —
    produce the same discriminated states against the live backend."""
    ctx = await _published_shop(client)
    slug = ctx["slug"]
    product_id = ctx["product_id"]
    shop_headers = {"X-Solai-Shop-Session": ctx["shop_session"]}

    await _set_stock(client, shop_headers, product_id, 0)
    oos = await client.get(f"/v1/buyer/shops/{slug}/products/{product_id}/or-gone")
    assert oos.status_code == 200, oos.text
    oos_body = oos.json()
    assert oos_body["kind"] == "product", oos_body
    assert oos_body["page"]["product"]["status"] == "oos", oos_body

    deleted = await client.delete(f"/v1/dashboard/products/{product_id}", headers=shop_headers)
    assert deleted.status_code == 200, deleted.text
    gone = await client.get(f"/v1/buyer/shops/{slug}/products/{product_id}/or-gone")
    assert gone.status_code == 200, gone.text
    assert gone.json()["kind"] == "gone", gone.json()

    missing = await client.get(f"/v1/buyer/shops/{slug}/products/does-not-exist/or-gone")
    assert missing.status_code == 200, missing.text
    assert missing.json()["kind"] == "gone", missing.json()


@pytest.mark.asyncio
async def test_concurrent_cod_orders_cannot_oversell_last_unit(client: AsyncClient) -> None:
    """place_cod_order previously had no reservation step at all (unlike the
    MoMo path, which soft-reserves in Redis before creating the order) — two
    concurrent COD placements against the last unit of stock could both pass
    the `qty > available_stock` check and both create a held order. Confirms
    exactly one of two simultaneous placements wins."""
    ctx = await _published_shop(client)
    slug = ctx["slug"]
    product_id = ctx["product_id"]
    shop_headers = {"X-Solai-Shop-Session": ctx["shop_session"]}

    await _set_stock(client, shop_headers, product_id, 1)

    product = await client.get(f"/v1/buyer/shops/{slug}/products/{product_id}")
    variant = product.json()["product"]["variants"][0]

    session_ids = []
    for _ in range(2):
        checkout = await client.post(
            "/v1/buyer/checkout-sessions",
            json={
                "slug": slug,
                "productId": product_id,
                "variant": variant,
                "qty": 1,
                "areaId": "kimironko",
            },
        )
        assert checkout.json()["ok"] is True, checkout.text
        session_ids.append(checkout.json()["sessionId"])

    results = await asyncio.gather(
        *(
            client.post("/v1/buyer/orders/cod", json=_place_input(sid, method="cod"))
            for sid in session_ids
        )
    )
    outcomes = [r.json() for r in results]
    successes = [o for o in outcomes if o.get("ok") is True]
    failures = [o for o in outcomes if o.get("ok") is False]
    assert len(successes) == 1, outcomes
    assert len(failures) == 1, outcomes
    assert failures[0]["reason"] == "oos", outcomes


@pytest.mark.asyncio
async def test_concurrent_release_and_confirm_received_do_not_double_credit(
    client: AsyncClient,
) -> None:
    """The seller's delivery-code release and the buyer's self-confirm both
    land on the same 'released' state with no row lock — only a ledger unique
    constraint stops a double-credit. Confirms both requests come back
    success-shaped (no unhandled 500 for the race's loser) and exactly one
    payout is recorded."""
    ctx = await _published_shop(client)
    slug = ctx["slug"]
    product_id = ctx["product_id"]
    shop_headers = {"X-Solai-Shop-Session": ctx["shop_session"]}

    product = await client.get(f"/v1/buyer/shops/{slug}/products/{product_id}")
    variant = product.json()["product"]["variants"][0]
    checkout = await client.post(
        "/v1/buyer/checkout-sessions",
        json={
            "slug": slug,
            "productId": product_id,
            "variant": variant,
            "qty": 1,
            "areaId": "kimironko",
        },
    )
    session_id = checkout.json()["sessionId"]
    placed = await client.post("/v1/buyer/orders/cod", json=_place_input(session_id, method="cod"))
    assert placed.json()["ok"] is True, placed.text
    order_id = placed.json()["orderId"]

    order = await client.get(f"/v1/buyer/orders/{order_id}")
    delivery_code = order.json()["deliveryCode"]

    seller_release = client.post(
        f"/v1/dashboard/orders/{order_id}/release",
        headers=shop_headers,
        json={"code": delivery_code},
    )
    buyer_confirm = client.post(
        "/v1/buyer/orders/confirm-received",
        json={"orderId": order_id, "phoneLast4": "2771"},
    )
    seller_result, buyer_result = await asyncio.gather(seller_release, buyer_confirm)

    assert seller_result.status_code == 200, seller_result.text
    assert buyer_result.status_code == 200, buyer_result.text
    assert seller_result.json()["ok"] is True, seller_result.text
    assert buyer_result.json()["ok"] is True, buyer_result.text

    dash = await client.get("/v1/dashboard/money", headers=shop_headers)
    payouts = [p for p in dash.json()["payouts"] if p["orderId"] == order_id]
    assert len(payouts) == 1, payouts
