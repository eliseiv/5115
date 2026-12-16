"""Service site published from CRM (admin API v1.12): admin writes and public pages.

Admin (``X-Admin-Key`` via ``require_admin`` on the parent ``/v1/admin`` router): ``GET``/``PUT
/v1/admin/site`` and ``PUT /v1/admin/site/settings``. Public, without a key: ``GET``/``HEAD``
``/``, ``/privacy``, ``/terms``, ``/support``; ``404`` until the first ``PUT /v1/admin/site``
(this instance never implemented the admin API v1.9 legal documents).
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse

from app.admin import site
from app.admin.site_render import CSP, render_page
from app.api_gateway.rate_limit import enforce_admin_limits
from app.config import get_settings
from app.deps import DbSession, client_ip
from app.errors import PayloadTooLargeError, RateLimitedError

# Length in code points; longer → 400 (general admin API v1.12 rule), not the header validator's
# 422: checked by hand.
_ACTOR_MAX = 255
Actor = Annotated[str | None, Header(alias="X-Admin-Actor")]

admin_router = APIRouter(prefix="/site", tags=["Admin (CRM service site)"])
public_router = APIRouter(tags=["Service site"])

_SITE_BODY: dict[str, Any] = {
    "requestBody": {"required": True, "content": {"application/json": {}}}
}


async def _admin_rate_limit(request: Request) -> None:
    if not await enforce_admin_limits(ip=client_ip(request)):
        raise RateLimitedError("admin rate limit exceeded")


def _actor(value: str | None) -> str | None:
    if value is not None and len(value) > _ACTOR_MAX:
        raise HTTPException(400, detail=f"X-Admin-Actor: longer than {_ACTOR_MAX} characters")
    return value


async def _read_body(request: Request, limit: int) -> bytes:
    # SizeLimitMiddleware checks only Content-Length; counting the bytes actually read bounds a
    # chunked body as well.
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise PayloadTooLargeError("request body exceeds limit")
        chunks.append(chunk)
    return b"".join(chunks)


def _public_base(request: Request) -> str:
    # Public links are HTTPS on a deployed instance; the host is SERVICE_DOMAIN when set.
    return "https://" + (get_settings().normalized_service_domain() or request.url.netloc)


@admin_router.get(
    "", dependencies=[Depends(_admin_rate_limit)], summary="CRM: состояние сайта сервиса"
)
async def get_site(session: DbSession) -> dict[str, Any]:
    return await site.state(session)


@admin_router.put(
    "",
    dependencies=[Depends(_admin_rate_limit)],
    openapi_extra=_SITE_BODY,
    summary="CRM: полная замена сайта сервиса",
)
async def put_site(request: Request, session: DbSession, actor: Actor = None) -> dict[str, Any]:
    author = _actor(actor)
    try:
        parsed = site.parse_site(await _read_body(request, site.BODY_LIMIT))
    except site.SiteError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    saved = await site.put(session, parsed, author)
    base = _public_base(request)
    return {
        "revision": saved.revision,
        "updated_at": site.iso(saved.updated_at),
        "pages": [
            {
                "page": page.page,
                "lang": page.lang,
                "sha256": page.sha256,
                "public_url": base + site.public_path(page.page, page.lang),
            }
            for page in parsed.pages
        ],
    }


@admin_router.put(
    "/settings",
    dependencies=[Depends(_admin_rate_limit)],
    openapi_extra=_SITE_BODY,
    summary="CRM: название приложения и email поддержки сайта",
)
async def put_site_settings(
    request: Request, session: DbSession, actor: Actor = None
) -> dict[str, Any]:
    author = _actor(actor)
    raw = await _read_body(request, get_settings().admin_size_limit_body)
    try:
        app_name, support_email = site.parse_settings(raw)
    except site.SiteError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    saved = await site.put_settings(session, app_name, support_email, author)
    if saved is None:
        raise HTTPException(409, detail="site is not published yet")
    return {"revision": saved.revision, "updated_at": site.iso(saved.updated_at)}


# --- Public pages -----------------------------------------------------------------------------


def _respond(request: Request, body: bytes, headers: dict[str, str]) -> Response:
    media_type = "text/html; charset=utf-8"
    if request.method == "HEAD":
        headers = {**headers, "Content-Length": str(len(body))}
        return Response(b"", media_type=media_type, headers=headers)
    return Response(body, media_type=media_type, headers=headers)


def _not_found(request: Request) -> Response:
    body = b"" if request.method == "HEAD" else b"Not found"
    return PlainTextResponse(body, status_code=404)


async def _page(request: Request, page: str, session: DbSession) -> Response:
    settings = await site.load_settings(session)
    if settings is None:
        return _not_found(request)
    lang = request.query_params.get("lang")
    if lang not in settings.codes:
        lang = settings.default_language
    record = await site.load_page(session, page, lang)
    if record is None:
        return _not_found(request)
    domain = get_settings().normalized_service_domain()
    html = render_page(
        settings,
        record,
        base_url=f"https://{domain}" if domain else "",
        year=dt.datetime.now(dt.UTC).year,
    )
    return _respond(
        request,
        html.encode(),
        {
            "X-Site-Sha256": record.sha256,
            "X-Site-Revision": settings.revision,
            "Content-Language": lang,
            "Cache-Control": "public, max-age=300",
            "Content-Security-Policy": CSP,
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        },
    )


@public_router.get("/", summary="Сайт сервиса: главная", response_class=Response)
@public_router.head("/", include_in_schema=False)
async def home(request: Request, session: DbSession) -> Response:
    return await _page(request, "home", session)


@public_router.get("/privacy", summary="Политика конфиденциальности", response_class=Response)
@public_router.head("/privacy", include_in_schema=False)
async def privacy(request: Request, session: DbSession) -> Response:
    return await _page(request, "privacy", session)


@public_router.get("/terms", summary="Условия использования", response_class=Response)
@public_router.head("/terms", include_in_schema=False)
async def terms(request: Request, session: DbSession) -> Response:
    return await _page(request, "terms", session)


@public_router.get("/support", summary="Поддержка", response_class=Response)
@public_router.head("/support", include_in_schema=False)
async def support(request: Request, session: DbSession) -> Response:
    return await _page(request, "support", session)
