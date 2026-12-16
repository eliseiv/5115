"""Integration: service site (admin API v1.12) on real PostgreSQL — storage, journal, pages."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.admin.site import EVENT_SITE_SETTINGS_UPDATED, EVENT_SITE_UPDATED, page_sha256
from app.config import get_settings
from tests.site_bodies import find, site_body

_SECRET = "crm-admin-key-site-integration-0123456789abcdef012345"
ACTOR = "crm:00000000-0000-0000-0000-000000000001"
H = {"X-Admin-Key": _SECRET, "X-Admin-Actor": ACTOR}
P = "/v1/admin"
ISO_Z = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z")
JOURNAL = "SELECT event_type, actor, payload FROM crm_site_changes ORDER BY id"


@pytest.fixture
async def client(
    db_sessionmaker: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    from app import deps
    from app.api_gateway.routers import admin_site, crm_admin
    from app.main import create_app

    async def allow(**_kwargs: Any) -> bool:
        return True

    monkeypatch.setattr(admin_site, "enforce_admin_limits", allow)
    monkeypatch.setattr(crm_admin, "enforce_admin_limits", allow)
    settings = get_settings()
    orig = settings.admin_api_secret, settings.admin_api_key, settings.service_domain
    settings.admin_api_secret, settings.admin_api_key, settings.service_domain = _SECRET, "", ""

    async def override_db() -> AsyncIterator[AsyncSession]:
        async with db_sessionmaker() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app = create_app()
    app.dependency_overrides[deps.get_db] = override_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac
    settings.admin_api_secret, settings.admin_api_key, settings.service_domain = orig


async def put_site(client: AsyncClient, body: dict[str, Any]) -> Any:
    return await client.put(P + "/site", json=body, headers=H)


def digest(body: dict[str, Any], page: str, lang: str = "en") -> str:
    item = find(body, page, lang)
    return page_sha256(item["title"], item["content"], item["effective_date"])


def digests(saved: dict[str, Any]) -> dict[str, str]:
    return {f"{p['page']}/{p['lang']}": p["sha256"] for p in saved["pages"]}


async def scalar(maker: async_sessionmaker[AsyncSession], sql: str) -> Any:
    async with maker() as session:
        return await session.scalar(text(sql))


async def journal(maker: async_sessionmaker[AsyncSession]) -> list[Any]:
    async with maker() as session:
        return list((await session.execute(text(JOURNAL))).all())


async def test_capabilities(client: AsyncClient) -> None:
    response = await client.get(P + "/capabilities", headers=H)
    assert response.status_code == 200
    assert response.json() == {"contract_version": 1, "features": ["service_site"]}
    assert (await client.get(P + "/capabilities")).status_code == 403
    assert (await client.get(P + "/capabilities", headers={"X-Admin-Key": "x"})).status_code == 401


async def test_site_lifecycle(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    empty = await client.get(P + "/site", headers=H)
    assert empty.status_code == 200
    assert empty.json() == {"revision": None, "updated_at": None, "settings": None, "pages": []}

    body = site_body(("en", "de"))
    body["support_email"] = "Support@Example.com"
    first = await put_site(client, body)
    assert first.status_code == 200, first.text
    saved = first.json()
    assert set(saved) == {"revision", "updated_at", "pages"}
    assert isinstance(saved["revision"], str) and 0 < len(saved["revision"]) <= 64
    assert ISO_Z.fullmatch(saved["updated_at"])
    assert [set(p) for p in saved["pages"]] == [{"page", "lang", "sha256", "public_url"}] * 8
    for item in saved["pages"]:
        assert item["sha256"] == digest(body, item["page"], item["lang"])

    state = (await client.get(P + "/site", headers=H)).json()
    assert state == {
        "revision": saved["revision"],
        "updated_at": saved["updated_at"],
        "settings": {
            "app_name": "Moviraq",
            "support_email": "Support@Example.com",
            "default_language": "en",
            "languages": ["en", "de"],
        },
        "pages": [{k: p[k] for k in ("page", "lang", "sha256")} for p in saved["pages"]],
    }
    assert await scalar(db_sessionmaker, "SELECT updated_by FROM crm_site") == ACTOR

    # Idempotent: the same body keeps revision and updated_at and writes nothing.
    repeat = await put_site(client, body)
    assert repeat.json() == saved
    assert len(await journal(db_sessionmaker)) == 1

    changed_body = site_body(("en", "de"))
    changed_body["support_email"] = "Support@Example.com"
    find(changed_body, "terms")["content"] = "## 1. Terms v2"
    changed = (await put_site(client, changed_body)).json()
    assert changed["revision"] != saved["revision"]
    assert changed["updated_at"] != saved["updated_at"]
    terms = next(p for p in changed["pages"] if (p["page"], p["lang"]) == ("terms", "en"))
    assert terms["sha256"] == digest(changed_body, "terms")

    # A -> B -> A: a content-addressed revision returns to A's value, which the contract allows.
    back = (await put_site(client, body)).json()
    assert back["revision"] == saved["revision"]

    rows = await journal(db_sessionmaker)
    assert [(event, actor) for event, actor, _ in rows] == [(EVENT_SITE_UPDATED, ACTOR)] * 3
    assert [payload for _, _, payload in rows] == [
        {"previous": None, "next": {"revision": saved["revision"], "pages": digests(saved)}},
        {
            "previous": {"revision": saved["revision"], "pages": digests(saved)},
            "next": {"revision": changed["revision"], "pages": digests(changed)},
        },
        {
            "previous": {"revision": changed["revision"], "pages": digests(changed)},
            "next": {"revision": saved["revision"], "pages": digests(saved)},
        },
    ]
    # The journal keeps revisions and digests, never the texts.
    async with db_sessionmaker() as session:
        dumped = await session.execute(text("SELECT payload::text FROM crm_site_changes"))
        values = dumped.scalars().all()
    for secret in ("Terms v2", "Moviraq", "Support@Example.com", "Overview", "Privacy Policy"):
        assert not any(secret in value for value in values), secret


async def test_invalid_put_keeps_the_previous_site(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    body = site_body()
    saved = (await put_site(client, body)).json()
    find(body, "privacy")["content"] = "contains \x00 NUL"
    rejected = await put_site(client, body)
    assert rejected.status_code == 422 and "U+0000" in rejected.json()["detail"]
    find(body, "privacy")["content"] = "ok"
    find(body, "home")["content"]["cta"] = {"label": "Get", "url": "http://apps.apple.com/x"}
    assert (await put_site(client, body)).status_code == 422
    long_actor = await client.put(
        P + "/site", json=site_body(), headers={**H, "X-Admin-Actor": "a" * 256}
    )
    assert long_actor.status_code == 400
    hostile = await client.put(P + "/site", content=b"[" * 200_000, headers=H)
    assert hostile.status_code == 422
    assert (await client.get(P + "/site", headers=H)).json()["revision"] == saved["revision"]
    assert len(await journal(db_sessionmaker)) == 1


async def test_language_removed_with_its_pages(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await put_site(client, site_body(("en", "de")))
    assert (await client.get("/privacy?lang=de")).headers["content-language"] == "de"
    only_english = await put_site(client, site_body(("en",)))
    assert [p["lang"] for p in only_english.json()["pages"]] == ["en"] * 4
    state = (await client.get(P + "/site", headers=H)).json()
    assert state["settings"]["languages"] == ["en"]
    assert {p["lang"] for p in state["pages"]} == {"en"}
    assert await scalar(db_sessionmaker, "SELECT count(*) FROM crm_site_pages") == 4
    fallback = await client.get("/privacy?lang=de")
    assert fallback.headers["content-language"] == "en"
    assert 'class="langs"' not in fallback.text


async def test_settings_change_name_and_email(
    client: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    payload = {"app_name": "Moviraq Pro", "support_email": "help@example.org"}
    early = await client.put(P + "/site/settings", json=payload, headers=H)
    assert early.status_code == 409 and isinstance(early.json()["detail"], str)
    assert await journal(db_sessionmaker) == []

    saved = (await put_site(client, site_body())).json()
    unchanged = await client.put(
        P + "/site/settings",
        json={"app_name": "Moviraq", "support_email": "support@example.com"},
        headers=H,
    )
    assert unchanged.json() == {"revision": saved["revision"], "updated_at": saved["updated_at"]}
    assert len(await journal(db_sessionmaker)) == 1

    response = await client.put(P + "/site/settings", json=payload, headers=H)
    assert response.status_code == 200, response.text
    changed = response.json()
    assert set(changed) == {"revision", "updated_at"}
    assert changed["revision"] != saved["revision"]
    assert changed["updated_at"] != saved["updated_at"]
    state = (await client.get(P + "/site", headers=H)).json()
    assert state["revision"] == changed["revision"]
    assert state["settings"]["app_name"] == "Moviraq Pro"
    # Page fingerprints do not depend on the name or the email.
    assert [p["sha256"] for p in state["pages"]] == [p["sha256"] for p in saved["pages"]]
    again = await client.put(P + "/site/settings", json=payload, headers=H)
    assert again.json() == changed

    rows = await journal(db_sessionmaker)
    assert len(rows) == 2
    event, actor, entry = rows[1]
    assert (event, actor) == (EVENT_SITE_SETTINGS_UPDATED, ACTOR)
    assert entry == {
        "previous": {"revision": saved["revision"]},
        "next": {"revision": changed["revision"]},
    }

    support = await client.get("/support")
    assert support.headers["x-site-revision"] == changed["revision"]
    assert '<a href="mailto:help@example.org">help@example.org</a>' in support.text
    assert "Moviraq Pro" in support.text and "support@example.com" not in support.text

    invalid = await client.put(
        P + "/site/settings", json={"app_name": "X", "support_email": "nope"}, headers=H
    )
    assert invalid.status_code == 422 and invalid.json()["detail"].startswith("support_email")
    assert len(await journal(db_sessionmaker)) == 2


async def test_public_pages(client: AsyncClient) -> None:
    for path in ("/", "/support", "/privacy", "/terms"):
        assert (await client.get(path)).status_code == 404
        assert (await client.head(path)).status_code == 404
    body = site_body(("en", "de"), default="de")
    saved = (await put_site(client, body)).json()
    for page in ("home", "privacy", "terms", "support"):
        path = "/" if page == "home" else f"/{page}"
        response = await client.get(path, params={"v": saved["revision"]})
        assert response.status_code == 200
        assert response.headers["content-type"] == "text/html; charset=utf-8"
        assert response.headers["x-site-sha256"] == digest(body, page, "de")
        assert response.headers["x-site-revision"] == saved["revision"]
        assert response.headers["content-language"] == "de"
        assert response.headers["cache-control"] == "public, max-age=300"
        assert response.headers["content-security-policy"].startswith("default-src 'none'")
        assert response.headers["referrer-policy"] == "no-referrer"
        english = await client.get(path, params={"lang": "en"})
        assert english.headers["x-site-sha256"] == digest(body, page, "en")
        head = await client.head(path)
        assert head.status_code == 200 and head.content == b""
        assert head.headers["x-site-sha256"] == response.headers["x-site-sha256"]
    unknown = await client.get("/terms?lang=fr")
    assert unknown.headers["content-language"] == "de"

    get_settings().service_domain = "https://api.example.test/"
    urls = [p["public_url"] for p in (await put_site(client, body)).json()["pages"]]
    assert urls[:4] == [
        "https://api.example.test/?lang=en",
        "https://api.example.test/privacy?lang=en",
        "https://api.example.test/terms?lang=en",
        "https://api.example.test/support?lang=en",
    ]


async def test_stored_values_are_escaped(client: AsyncClient) -> None:
    payload = '<script>alert("x")</script>'
    body = site_body()
    body["app_name"] = payload
    body["languages"][0]["name"] = payload
    body["languages"][0]["labels"]["nav_home"] = payload
    home = find(body, "home")
    home["title"] = payload
    home["content"]["hero"] = {"title": payload, "subtitle": payload}
    home["content"]["faq"] = [{"question": payload, "answer": payload}]
    find(body, "support")["content"] = (
        f"{payload} {{{{support_email}}}} [x](javascript:alert(1)) ![i](data:image/png;base64,AA)"
    )
    assert (await put_site(client, body)).status_code == 200
    for path in ("/", "/support"):
        html = (await client.get(path)).text
        assert "<script" not in html and "javascript:" not in html and "<img" not in html
        assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in html
    assert '<a href="mailto:support@example.com">' in (await client.get("/support")).text
