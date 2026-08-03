"""Unit: broadapps subscription cancel (GET subscriptions + POST cancel)."""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.billing_cloudpayments.checkout import CloudPaymentsCheckoutClient
from app.config import get_settings
from app.errors import UpstreamError

_USER = uuid.UUID("01828643-fe2f-4160-b457-1242c3dee31b")


@pytest.mark.asyncio
async def test_cancel_subscription_no_active_returns_found_false() -> None:
    settings = get_settings()
    settings.cloudpayments_app_id = "app-uuid"
    settings.cloudpayments_api_token = "secret"
    client = CloudPaymentsCheckoutClient(settings)

    list_resp = MagicMock()
    list_resp.status_code = 200
    list_resp.json.return_value = {"data": []}

    mock_http = AsyncMock()
    mock_http.get = AsyncMock(return_value=list_resp)
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=None)

    with patch("app.billing_cloudpayments.checkout.httpx.AsyncClient", return_value=mock_http):
        result = await client.cancel_subscription(user_id=_USER)

    assert result.found is False
    assert mock_http.post.await_count == 0


@pytest.mark.asyncio
async def test_cancel_subscription_success() -> None:
    settings = get_settings()
    settings.cloudpayments_app_id = "app-uuid"
    settings.cloudpayments_api_token = "secret"
    client = CloudPaymentsCheckoutClient(settings)

    list_resp = MagicMock()
    list_resp.status_code = 200
    list_resp.json.return_value = {"data": [{"subscription_id": "sub-1", "status": "active"}]}
    cancel_resp = MagicMock()
    cancel_resp.status_code = 200
    cancel_resp.json.return_value = {
        "status": "canceled",
        "canceled_at": "2026-08-03T12:00:00Z",
        "already_canceled": False,
    }

    mock_http = AsyncMock()
    mock_http.get = AsyncMock(return_value=list_resp)
    mock_http.post = AsyncMock(return_value=cancel_resp)
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=None)

    with patch("app.billing_cloudpayments.checkout.httpx.AsyncClient", return_value=mock_http):
        result = await client.cancel_subscription(user_id=_USER)

    assert result.found is True
    assert result.status == "canceled"
    assert result.canceled_at == "2026-08-03T12:00:00Z"
    mock_http.post.assert_awaited_once()


@pytest.mark.asyncio
async def test_cancel_subscription_upstream_error_raises_502() -> None:
    settings = get_settings()
    settings.cloudpayments_app_id = "app-uuid"
    settings.cloudpayments_api_token = "secret"
    client = CloudPaymentsCheckoutClient(settings)

    list_resp = MagicMock()
    list_resp.status_code = 500
    list_resp.json.return_value = {}

    mock_http = AsyncMock()
    mock_http.get = AsyncMock(return_value=list_resp)
    mock_http.__aenter__ = AsyncMock(return_value=mock_http)
    mock_http.__aexit__ = AsyncMock(return_value=None)

    with (
        patch("app.billing_cloudpayments.checkout.httpx.AsyncClient", return_value=mock_http),
        pytest.raises(UpstreamError),
    ):
        await client.cancel_subscription(user_id=_USER)
