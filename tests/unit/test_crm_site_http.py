"""HTTP surface of the service site (admin API v1.12) without a database: storage is faked."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.admin import site
from app.admin.site import Page, Settings, parse_site
from app.admin.site_render import CSP
from app.config import get_settings
from tests.site_bodies import find, site_body

_SECRET = "crm-admin-key-site-unit-0123456789abcdef0123456789"
H = {"X-Admin-Key": _SECRET, "X-Admin-Actor": "crm:test"}
UPDATED = dt.datetime(2026, 12, 14, 10, 0, tzinfo=dt.UTC)
SETTINGS_BODY = {"app_name": "a", "support_email": "a@b.co"}


class FakeStore:
    def __init__(self) -> None:
        self.settings: Settings | None = None
        self.pages: dict[tuple[str, str], Page] = {}
        self.actors: list[str | None] = []

    def publish(self, body: dict[str, Any]) -> None:
        self.save(parse_site(json.dumps(body).encode()))

    def save(self, parsed: site.Site) -> Settings:
        self.settings = Settings(
            parsed.app_name,
            parsed.support_email,
            parsed.default_language,
            parsed.languages,
            "rev-1",
            UPDATED,
        )
        self.pages = {(p.page, p.lang): p for p in parsed.pages}
        return self.settings


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> FakeStore:
    from app.api_gateway.routers import admin_site, crm_admin

    fake = FakeStore()

    async def load_settings(_session: Any) -> Settings | None:
        return fake.settings

    async def load_page(_session: Any, page: str, lang: str) -> Page | None:
        return fake.pages.get((page, lang))

    async def put(_session: Any, parsed: site.Site, actor: str | None) -> Settings:
        fake.actors.append(actor)
        return fake.save(parsed)

    async def put_settings(_session: Any, name: str, email: str, actor: str | None) -> Any:
        fake.actors.append(actor)
        if fake.settings is None:
            return None
        fake.settings = Settings(
            name,
            email,
            fake.settings.default_language,
            fake.settings.languages,
            "rev-2",
            UPDATED,
        )
        return fake.settings

    async def allow(**_kwargs: Any) -> bool:
        return True

    monkeypatch.setattr(site, "load_settings", load_settings)
    monkeypatch.setattr(site, "load_page", load_page)
    monkeypatch.setattr(site, "put", put)
    monkeypatch.setattr(site, "put_settings", put_settings)
    monkeypatch.setattr(admin_site, "enforce_admin_limits", allow)
    monkeypatch.setattr(crm_admin, "enforce_admin_limits", allow)
    return fake


@pytest.fixture
def client(store: FakeStore) -> Iterator[TestClient]:
    from app import deps
    from app.main import create_app

    settings = get_settings()
    orig = settings.admin_api_secret, settings.admin_api_key, settings.service_domain
    settings.admin_api_secret, settings.admin_api_key, settings.service_domain = _SECRET, "", ""

    async def no_db() -> AsyncIterator[None]:
        yield None

    application = create_app()
    application.dependency_overrides[deps.get_db] = no_db
    # No `with`: the lifespan (background loops, DB) is not started.
    yield TestClient(application, base_url="http://test")
    settings.admin_api_secret, settings.admin_api_key, settings.service_domain = orig


def chunks(size: int, total: int) -> Iterator[bytes]:
    # A generator body: httpx sends it chunked, without Content-Length.
    sent = 0
    while sent < total:
        part = min(size, total - sent)
        sent += part
        yield b" " * part


# --- Authorization and capabilities -----------------------------------------------------------


def test_site_requires_the_admin_key(client: TestClient) -> None:
    calls = (
        ("PUT", "/v1/admin/site", site_body()),
        ("GET", "/v1/admin/site", None),
        ("PUT", "/v1/admin/site/settings", SETTINGS_BODY),
        ("GET", "/v1/admin/capabilities", None),
    )
    for method, path, body in calls:
        missing = client.request(method, path, json=body)
        wrong = client.request(method, path, json=body, headers={"X-Admin-Key": "wrong"})
        assert missing.status_code == 403, (path, missing.text)
        assert wrong.status_code == 401, (path, wrong.text)


def test_capabilities_declare_exactly_service_site(client: TestClient) -> None:
    response = client.get("/v1/admin/capabilities", headers=H)
    assert response.status_code == 200
    assert response.json() == {"contract_version": 1, "features": ["service_site"]}


# --- §12.1 general rules ----------------------------------------------------------------------


def test_actor_over_255_code_points_is_400(client: TestClient, store: FakeStore) -> None:
    long_actor = {**H, "X-Admin-Actor": "a" * 256}
    assert client.put("/v1/admin/site", json=site_body(), headers=long_actor).status_code == 400
    settings = client.put("/v1/admin/site/settings", json=SETTINGS_BODY, headers=long_actor)
    assert settings.status_code == 400
    assert store.actors == []
    ok = client.put("/v1/admin/site", json=site_body(), headers={**H, "X-Admin-Actor": "a" * 255})
    assert ok.status_code == 200 and store.actors == ["a" * 255]


def test_put_site_rejects_invalid_bodies_with_a_message(client: TestClient) -> None:
    body = site_body()
    find(body, "home")["content"]["cta"]["url"] = "javascript:alert(1)"
    response = client.put("/v1/admin/site", json=body, headers=H)
    assert response.status_code == 422
    assert response.json()["detail"] == (
        "pages[0].content.cta.url: must start with https://apps.apple.com/"
    )
    garbage = client.put("/v1/admin/site", content=b"{", headers=H)
    assert garbage.status_code == 422 and garbage.json()["detail"] == "body: not valid UTF-8 JSON"
    bad_settings = client.put(
        "/v1/admin/site/settings", json={"app_name": "", "support_email": "a@b.co"}, headers=H
    )
    assert bad_settings.status_code == 422
    assert bad_settings.json()["detail"] == "app_name: length must be 1..64 characters"
    extra = client.put("/v1/admin/site/settings", json={**SETTINGS_BODY, "theme": "x"}, headers=H)
    assert extra.status_code == 422 and extra.json()["detail"] == "body: unknown keys theme"


@pytest.mark.parametrize(
    ("payload", "detail"),
    [
        (b'{"app_name":"a","app_name":"b"}', "body: duplicate keys in a JSON object"),
        (b'{"app_name": NaN}', "body: NaN is not valid JSON"),
        (b"[" * 200_000, "body: not valid UTF-8 JSON"),
        (b'{"app_name": ' + b"1" * 5000 + b"}", "body: not valid UTF-8 JSON"),
    ],
    ids=["duplicate-key", "nan", "deep-nesting", "int-5000-digits"],
)
def test_hostile_json_is_422_with_its_text(
    client: TestClient, store: FakeStore, payload: bytes, detail: str
) -> None:
    paths = ["/v1/admin/site"]
    if len(payload) <= get_settings().admin_size_limit_body:
        paths.append("/v1/admin/site/settings")
    for path in paths:
        response = client.put(path, content=payload, headers=H)
        assert response.status_code == 422, (path, response.text)
        assert response.json()["detail"] == detail
    assert store.actors == []


def test_lone_surrogate_unknown_key_is_a_serialisable_422(client: TestClient) -> None:
    raw = json.dumps(site_body())[:-1] + ', "\\ud800": 1}'
    response = client.put("/v1/admin/site", content=raw.encode(), headers=H)
    assert response.status_code == 422
    assert response.json() == {"detail": "body: unknown keys \\ud800"}


# --- Body limits ------------------------------------------------------------------------------


def test_put_site_accepts_bodies_above_the_general_limit(client: TestClient) -> None:
    # Above SIZE_LIMIT_BODY but within the site limit: reaches validation (422).
    padded = json.dumps(site_body()).encode()[:-1] + b',"x":"' + b"a" * 600_000 + b'"}'
    assert len(padded) > get_settings().size_limit_body
    response = client.put("/v1/admin/site", content=padded, headers=H)
    assert response.status_code == 422 and response.json()["detail"] == "body: unknown keys x"


def test_put_site_over_4_mib_is_413(client: TestClient, store: FakeStore) -> None:
    limit = site.BODY_LIMIT
    assert limit == 4 * 1024 * 1024
    declared = client.put("/v1/admin/site", content=b" " * (limit + 1), headers=H)
    assert declared.status_code == 413
    assert declared.json()["error"]["code"] == "payload_too_large"
    streamed = client.put("/v1/admin/site", content=chunks(1024 * 1024, limit + 1), headers=H)
    assert streamed.status_code == 413
    assert streamed.json()["error"]["code"] == "payload_too_large"
    assert store.actors == []


def test_put_settings_over_the_admin_limit_is_413(client: TestClient, store: FakeStore) -> None:
    store.publish(site_body())
    limit = get_settings().admin_size_limit_body
    assert limit == 8 * 1024
    declared = client.put("/v1/admin/site/settings", content=b" " * (limit + 1), headers=H)
    assert declared.status_code == 413
    streamed = client.put("/v1/admin/site/settings", content=chunks(4 * 1024, limit + 1), headers=H)
    assert streamed.status_code == 413
    assert store.actors == []


def test_site_body_limit_is_scoped_to_put_site() -> None:
    from app.api_gateway.middleware import SizeLimitMiddleware

    async def noop(scope: object, receive: object, send: object) -> None:  # pragma: no cover
        return None

    middleware = SizeLimitMiddleware(noop)  # type: ignore[arg-type]
    general = get_settings().size_limit_body
    assert middleware._limit_for("/v1/admin/site", "PUT") == site.BODY_LIMIT
    for path, method in (
        ("/v1/admin/site", "GET"),
        ("/v1/admin/site", "POST"),
        ("/v1/admin/site/settings", "PUT"),
        ("/v1/admin/site/", "PUT"),
    ):
        assert middleware._limit_for(path, method) == general, (path, method)


# --- Admin writes -----------------------------------------------------------------------------


def test_put_site_response(client: TestClient) -> None:
    response = client.put("/v1/admin/site", json=site_body(("en", "de")), headers=H)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["revision"] == "rev-1" and body["updated_at"] == "2026-12-14T10:00:00Z"
    assert [(p["page"], p["lang"], p["public_url"]) for p in body["pages"]] == [
        ("home", "en", "https://test/?lang=en"),
        ("privacy", "en", "https://test/privacy?lang=en"),
        ("terms", "en", "https://test/terms?lang=en"),
        ("support", "en", "https://test/support?lang=en"),
        ("home", "de", "https://test/?lang=de"),
        ("privacy", "de", "https://test/privacy?lang=de"),
        ("terms", "de", "https://test/terms?lang=de"),
        ("support", "de", "https://test/support?lang=de"),
    ]
    assert all(len(p["sha256"]) == 64 for p in body["pages"])


def test_put_settings_before_and_after_the_site(client: TestClient, store: FakeStore) -> None:
    payload = {"app_name": "Moviraq Pro", "support_email": "help@example.org"}
    early = client.put("/v1/admin/site/settings", json=payload, headers=H)
    assert early.status_code == 409 and isinstance(early.json()["detail"], str)
    store.publish(site_body())
    response = client.put("/v1/admin/site/settings", json=payload, headers=H)
    assert response.status_code == 200
    assert response.json() == {"revision": "rev-2", "updated_at": "2026-12-14T10:00:00Z"}


# --- Public pages -----------------------------------------------------------------------------


def test_unpublished_site_is_404(client: TestClient) -> None:
    # This instance never had the v1.9 legal documents: every page is 404 until the first PUT.
    for path in ("/", "/support", "/privacy", "/terms"):
        assert client.get(path).status_code == 404
        head = client.head(path)
        assert head.status_code == 404 and head.content == b""


def test_public_page_headers_and_head(client: TestClient, store: FakeStore) -> None:
    store.publish(site_body(("en", "de"), default="de"))
    for path, page in (
        ("/", "home"),
        ("/privacy", "privacy"),
        ("/terms", "terms"),
        ("/support", "support"),
    ):
        response = client.get(path, params={"v": "rev-1"})
        assert response.status_code == 200
        assert response.headers["content-type"] == "text/html; charset=utf-8"
        assert response.headers["x-site-sha256"] == store.pages[(page, "de")].sha256
        assert response.headers["x-site-revision"] == "rev-1"
        assert response.headers["content-language"] == "de"
        assert response.headers["cache-control"] == "public, max-age=300"
        assert response.headers["content-security-policy"] == CSP
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        head = client.head(path)
        assert head.status_code == 200 and head.content == b""
        assert head.headers["content-length"] == str(len(response.content))
        assert head.headers["x-site-sha256"] == response.headers["x-site-sha256"]
    assert CSP == (
        "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; base-uri 'none'; "
        "form-action 'none'; frame-ancestors 'none'"
    )


def test_language_selection(client: TestClient, store: FakeStore) -> None:
    store.publish(site_body(("en", "de")))
    english = client.get("/support")
    assert english.headers["content-language"] == "en"
    german = client.get("/support?lang=de&v=x")
    assert german.headers["content-language"] == "de"
    assert german.headers["x-site-sha256"] == store.pages[("support", "de")].sha256
    assert "<h1>Support de</h1>" in german.text
    assert 'href="/support?lang=en" hreflang="en"' in german.text
    for unknown in ("fr", "DE", "", "de-DE", "<x>"):
        response = client.get("/support", params={"lang": unknown})
        assert response.headers["content-language"] == "en"


def test_single_language_has_no_switcher(client: TestClient, store: FakeStore) -> None:
    store.publish(site_body())
    assert 'class="langs"' not in client.get("/").text
    store.publish(site_body(("en", "ja")))
    assert 'class="langs"' in client.get("/").text


def test_each_site_path_has_one_get_route(client: TestClient) -> None:
    routes = [route for route in client.app.routes if isinstance(route, APIRoute)]  # type: ignore[attr-defined]
    for path in ("/", "/privacy", "/terms", "/support"):
        getters = [route for route in routes if route.path == path and "GET" in route.methods]
        assert len(getters) == 1, path
