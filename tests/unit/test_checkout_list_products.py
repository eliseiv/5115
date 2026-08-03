"""Unit: broadapps product catalog fetch (GET /apps/{app_id}/products)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.billing_cloudpayments.checkout import CloudPaymentsCheckoutClient
from app.config import get_settings


@pytest.mark.asyncio
async def test_list_products_returns_none_when_unconfigured() -> None:
    settings = get_settings()
    orig_app = settings.cloudpayments_app_id
    orig_token = settings.cloudpayments_api_token
    settings.cloudpayments_app_id = ""
    settings.cloudpayments_api_token = ""
    try:
        client = CloudPaymentsCheckoutClient(settings)
        assert await client.list_products() is None
    finally:
        settings.cloudpayments_app_id = orig_app
        settings.cloudpayments_api_token = orig_token


@pytest.mark.asyncio
async def test_list_products_parses_data_list() -> None:
    settings = get_settings()
    orig_app = settings.cloudpayments_app_id
    orig_token = settings.cloudpayments_api_token
    settings.cloudpayments_app_id = "app-uuid"
    settings.cloudpayments_api_token = "secret"
    try:
        client = CloudPaymentsCheckoutClient(settings)
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "data": [{"code": "week_6.99", "payment_type": "subscription", "status": "active"}]
        }
        mock_http = AsyncMock()
        mock_http.get = AsyncMock(return_value=mock_resp)
        mock_http.__aenter__ = AsyncMock(return_value=mock_http)
        mock_http.__aexit__ = AsyncMock(return_value=None)
        with patch("app.billing_cloudpayments.checkout.httpx.AsyncClient", return_value=mock_http):
            data = await client.list_products()
        assert data is not None
        assert len(data) == 1
        assert data[0]["code"] == "week_6.99"
    finally:
        settings.cloudpayments_app_id = orig_app
        settings.cloudpayments_api_token = orig_token
