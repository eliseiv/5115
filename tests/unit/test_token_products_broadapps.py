"""Unit: map broadapps product dicts to TokenProduct."""

from __future__ import annotations

from app.api_gateway.routers.token_purchase import _from_broadapps


def test_from_broadapps_subscription() -> None:
    item = {
        "code": "week_6.99",
        "name": "Недельная",
        "payment_type": "subscription",
        "subscription_interval_unit": "week",
        "price_amount": "699.00",
        "price_currency": "RUB",
        "status": "active",
    }
    product = _from_broadapps(item, {})
    assert product is not None
    assert product.productId == "week_6.99"
    assert product.kind == "subscription"
    assert product.price == 699
    assert product.credits is None


def test_from_broadapps_tokens_with_credits_map() -> None:
    item = {
        "code": "100_tokens",
        "payment_type": "one_time",
        "price_amount": 299,
        "status": "active",
    }
    product = _from_broadapps(item, {"100_tokens": 100})
    assert product is not None
    assert product.kind == "tokens"
    assert product.credits == 100


def test_from_broadapps_skips_inactive() -> None:
    assert _from_broadapps({"code": "x", "status": "archived"}, {}) is None
