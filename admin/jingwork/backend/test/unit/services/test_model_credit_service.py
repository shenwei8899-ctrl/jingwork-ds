"""实际用量的缓存计费与不可信输入边界。"""

from decimal import Decimal

import pytest
from fastapi import HTTPException

from yuxi.services.model_credit_service import usage_credits


PRICE = {"input": "10", "output": "20", "cache_read": "1", "cache_write": "5"}


def test_cached_tokens_are_not_charged_twice():
    """缓存读写包含在输入总数内，以独立费率结算。"""
    usage = {
        "input_tokens": 1000,
        "output_tokens": 100,
        "input_token_details": {"cache_read": 600, "cache_creation": 100},
    }
    assert usage_credits(usage, PRICE) == Decimal("0.610000")


@pytest.mark.parametrize(
    "usage",
    [
        {"input_tokens": -1, "output_tokens": 10},
        {"input_tokens": True, "output_tokens": 10},
        {"input_tokens": 100},
        {"input_tokens": 100, "output_tokens": 10, "input_token_details": {"cache_read": 101}},
        {"input_tokens": 100, "output_tokens": 10, "input_token_details": {"cache_creation": -1}},
    ],
)
def test_invalid_usage_cannot_change_credit_balances(usage):
    """未知、负数和不一致用量不能形成有效扣费事实。"""
    with pytest.raises(HTTPException) as error:
        usage_credits(usage, PRICE)
    assert error.value.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("source,allowed", [("user_default", True), ("provider", False)])
async def test_managed_reservation_checks_credential_source_without_requiring_shared_key(monkeypatch, source, allowed):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from yuxi.services import model_credit_service as service

    db = SimpleNamespace(add=lambda _: None, commit=AsyncMock())

    @asynccontextmanager
    async def session():
        yield db

    monkeypatch.setattr(service.pg_manager, "get_async_session_context", session)
    monkeypatch.setattr(
        service,
        "effective_policy",
        AsyncMock(
            return_value={
                "managed": True,
                "default_model": "company:chat",
                "prices": {"company:chat": PRICE},
                "max_output_tokens": 64,
                "monthly_credits": 10000,
            }
        ),
    )
    monkeypatch.setattr(
        service.model_cache,
        "get_model_info",
        lambda _: SimpleNamespace(api_key="", extra={"chat_api_key_source": source}),
    )
    balances = [SimpleNamespace(spent=Decimal(0), reserved=Decimal(0)) for _ in range(2)]
    lock = AsyncMock(return_value=balances)
    monkeypatch.setattr(service.ModelCreditRepository, "locked_balances", lock)
    if allowed:
        _, spec, cap = await service.reserve_call("user", "company:chat", 10)
        assert (spec, cap) == ("company:chat", 64)
        assert balances[0].reserved > 0 and balances[0].reserved == balances[1].reserved
        db.commit.assert_awaited_once()
    else:
        with pytest.raises(HTTPException) as caught:
            await service.reserve_call("user", "company:chat", 10)
        assert caught.value.status_code == 503
        lock.assert_not_awaited()
        db.commit.assert_not_awaited()
