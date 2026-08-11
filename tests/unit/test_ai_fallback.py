"""Unit tests for the provider-chain fallback/retry logic — no network calls."""

from __future__ import annotations

import pytest

from app.ai.fallback import call_with_fallback


class _Provider:
    def __init__(self, name: str) -> None:
        self.name = name
        self.calls = 0


@pytest.mark.asyncio
async def test_primary_success_never_calls_fallback() -> None:
    primary = _Provider("primary")
    fallback = _Provider("fallback")

    async def call(p: _Provider) -> str:
        p.calls += 1
        return f"ok:{p.name}"

    result = await call_with_fallback(
        [("primary", primary), ("fallback", fallback)], operation="test.op", call=call
    )
    assert result == "ok:primary"
    assert primary.calls == 1
    assert fallback.calls == 0


@pytest.mark.asyncio
async def test_primary_failure_falls_through_to_fallback() -> None:
    primary = _Provider("primary")
    fallback = _Provider("fallback")

    async def call(p: _Provider) -> str:
        p.calls += 1
        if p.name == "primary":
            raise RuntimeError("primary is down")
        return f"ok:{p.name}"

    result = await call_with_fallback(
        [("primary", primary), ("fallback", fallback)],
        operation="test.op",
        call=call,
        max_retries=0,
    )
    assert result == "ok:fallback"
    assert primary.calls == 1
    assert fallback.calls == 1


@pytest.mark.asyncio
async def test_retries_before_falling_through() -> None:
    primary = _Provider("primary")
    fallback = _Provider("fallback")

    async def call(p: _Provider) -> str:
        p.calls += 1
        if p.name == "primary":
            raise RuntimeError("flaky")
        return "ok:fallback"

    await call_with_fallback(
        [("primary", primary), ("fallback", fallback)],
        operation="test.op",
        call=call,
        max_retries=2,
    )
    assert primary.calls == 3  # 1 initial + 2 retries
    assert fallback.calls == 1


@pytest.mark.asyncio
async def test_all_providers_failing_raises() -> None:
    primary = _Provider("primary")
    fallback = _Provider("fallback")

    async def call(p: _Provider) -> str:
        raise RuntimeError(f"{p.name} is down")

    with pytest.raises(RuntimeError, match="All AI providers failed"):
        await call_with_fallback(
            [("primary", primary), ("fallback", fallback)],
            operation="test.op",
            call=call,
            max_retries=0,
        )


@pytest.mark.asyncio
async def test_empty_chain_raises() -> None:
    async def call(p: object) -> str:
        return "unreachable"

    with pytest.raises(RuntimeError, match="No AI providers configured"):
        await call_with_fallback([], operation="test.op", call=call)
