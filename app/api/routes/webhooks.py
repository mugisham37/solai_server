"""Payment provider webhooks — signature-verified even for fake provider."""

from __future__ import annotations

import json
import time

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from app.api.deps import DbSession
from app.core.metrics import observe_webhook_lag
from app.payments.provider import get_payment_provider
from app.services.buyer import BuyerService, MOMO_KEY

router = APIRouter(prefix="/v1/webhooks", tags=["webhooks"])


@router.post("/payments")
async def payment_webhook(request: Request, session: DbSession) -> Response:
    provider = get_payment_provider()
    payload = await request.body()
    headers = {k.lower(): v for k, v in request.headers.items()}
    if "x-solai-signature" in headers:
        headers["X-Solai-Signature"] = headers["x-solai-signature"]
    try:
        event = await provider.handle_webhook(payload, headers)
    except PermissionError:
        return JSONResponse(status_code=401, content={"ok": False, "error": "invalid_signature"})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(
            status_code=400, content={"ok": False, "error": str(exc)}
        )

    redis = request.app.state.redis
    buyer = BuyerService(session, redis, provider)

    # Lag from MoMo prompt start → webhook arrival
    session_id = await redis.get(f"buyer:momo_ref:{event.providerRef}")
    if session_id:
        raw = await redis.get(MOMO_KEY.format(id=session_id))
        if raw:
            try:
                started = float(json.loads(raw).get("startedAt") or 0)
                if started:
                    observe_webhook_lag(time.time() - started)
            except Exception:  # noqa: BLE001
                pass

    handled = await buyer.handle_collection_webhook(event.providerRef, event.kind)
    return JSONResponse(
        content={
            "ok": True,
            "kind": event.kind,
            "providerRef": event.providerRef,
            **{k: v for k, v in handled.items() if k != "ok"},
        }
    )
