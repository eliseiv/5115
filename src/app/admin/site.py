"""Service site published from CRM (admin API v1.12): validation, fingerprints, storage.

The body of ``PUT /v1/admin/site`` is validated by hand rather than by a pydantic model: every
rule of the contract maps to one check with an operator-readable message, and the same walk
normalises the body into what is stored and hashed.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

PAGES = ("home", "privacy", "terms", "support")
DATED_PAGES = ("privacy", "terms")
LABEL_KEYS = (
    "nav_home",
    "nav_support",
    "nav_privacy",
    "nav_terms",
    "how_it_works",
    "features",
    "faq",
    "effective_date",
    "contact",
    "language",
)
BODY_LIMIT = 4 * 1024 * 1024
# Change journal (crm_site_changes): only on a new revision; revisions and page digests, no texts.
EVENT_SITE_UPDATED = "admin_site_updated"
EVENT_SITE_SETTINGS_UPDATED = "admin_site_settings_updated"
EMAIL_TOKEN = "{{support_email}}"
CTA_URL_PREFIX = "https://apps.apple.com/"

EMAIL_RE = re.compile(
    r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+"
)
_LANG_RE = re.compile(r"[a-z]{2}")
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_TOP_KEYS = ("app_name", "support_email", "default_language", "languages", "pages")
_LANGUAGE_KEYS = ("code", "name", "labels")
_PAGE_KEYS = ("page", "lang", "title", "effective_date", "content")


class SiteError(ValueError):
    """The body violates the contract; the message is shown to the CRM operator."""


@dataclass(frozen=True)
class Page:
    page: str
    lang: str
    title: str
    effective_date: str | None
    content: Any
    sha256: str


@dataclass(frozen=True)
class Site:
    app_name: str
    support_email: str
    default_language: str
    languages: list[dict[str, Any]]
    pages: list[Page]


@dataclass(frozen=True)
class Settings:
    """The stored site without page texts: enough to choose a language and draw the frame."""

    app_name: str
    support_email: str
    default_language: str
    languages: list[dict[str, Any]]
    revision: str
    updated_at: dt.datetime

    @property
    def codes(self) -> list[str]:
        return [language["code"] for language in self.languages]

    def language(self, code: str) -> dict[str, Any]:
        return next(language for language in self.languages if language["code"] == code)


def canonical_json(value: Any) -> bytes:
    """Sorted keys, no whitespace, non-ASCII as is: the byte form every instance hashes."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def page_sha256(title: str, content: Any, effective_date: str | None) -> str:
    document = {"title": title, "content": content, "effective_date": effective_date}
    return hashlib.sha256(canonical_json(document)).hexdigest()


def _revision(
    app_name: str,
    support_email: str,
    default_language: str,
    languages: list[dict[str, Any]],
    pages: dict[str, str],
) -> str:
    # Content-addressed: the same site always has the same revision, any change gives a new one.
    state = {
        "app_name": app_name,
        "support_email": support_email,
        "default_language": default_language,
        "languages": languages,
        "pages": pages,
    }
    return hashlib.sha256(canonical_json(state)).hexdigest()


# --- Validation -------------------------------------------------------------------------------


def _string(value: Any, path: str, low: int, high: int) -> str:
    if not isinstance(value, str):
        raise SiteError(f"{path}: must be a string")
    if not low <= len(value) <= high:
        raise SiteError(f"{path}: length must be {low}..{high} characters")
    # PostgreSQL text and jsonb cannot hold U+0000; lone surrogates cannot be encoded as UTF-8.
    if "\x00" in value:
        raise SiteError(f"{path}: must not contain U+0000")
    try:
        value.encode()
    except UnicodeEncodeError as exc:
        raise SiteError(f"{path}: must be valid Unicode") from exc
    return value


def _object(value: Any, path: str, keys: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SiteError(f"{path}: must be an object")
    missing = [key for key in keys if key not in value]
    if missing:
        raise SiteError(f"{path}: missing keys {', '.join(missing)}")
    extra = sorted(set(value) - set(keys))
    if extra:
        # ascii(): a key with a lone surrogate must not break the error response encoding.
        raise SiteError(f"{path}: unknown keys {', '.join(ascii(key)[1:-1] for key in extra)}")
    return value


def _array(value: Any, path: str, low: int, high: int) -> list[Any]:
    if not isinstance(value, list):
        raise SiteError(f"{path}: must be an array")
    if not low <= len(value) <= high:
        raise SiteError(f"{path}: must have {low}..{high} items")
    return value


def validate_app_name(value: Any, path: str = "app_name") -> str:
    name = _string(value, path, 1, 64)
    if _CONTROL_RE.search(name):
        raise SiteError(f"{path}: must not contain control characters")
    return name


def validate_support_email(value: Any, path: str = "support_email") -> str:
    email = _string(value, path, 1, 254)
    if not EMAIL_RE.fullmatch(email):
        raise SiteError(f"{path}: not a valid email address")
    return email


def _items(value: Any, path: str, high: int, keys: tuple[str, str], limits: tuple[int, int]) -> Any:
    items = _array(value, path, 0, high)
    for index, item in enumerate(items):
        where = f"{path}[{index}]"
        _object(item, where, keys)
        for key, limit in zip(keys, limits, strict=True):
            _string(item[key], f"{where}.{key}", 1, limit)
    return items


def _home(value: Any, path: str) -> dict[str, Any]:
    home = _object(value, path, ("hero", "cta", "steps", "features", "faq"))
    hero = _object(home["hero"], f"{path}.hero", ("title", "subtitle"))
    _string(hero["title"], f"{path}.hero.title", 1, 120)
    _string(hero["subtitle"], f"{path}.hero.subtitle", 1, 300)
    if home["cta"] is not None:
        cta = _object(home["cta"], f"{path}.cta", ("label", "url"))
        _string(cta["label"], f"{path}.cta.label", 1, 40)
        url = _string(cta["url"], f"{path}.cta.url", 1, 2048)
        if not url.startswith(CTA_URL_PREFIX):
            raise SiteError(f"{path}.cta.url: must start with {CTA_URL_PREFIX}")
    _items(home["steps"], f"{path}.steps", 6, ("title", "text"), (80, 300))
    _items(home["features"], f"{path}.features", 12, ("title", "text"), (80, 300))
    _items(home["faq"], f"{path}.faq", 12, ("question", "answer"), (200, 1000))
    return home


def _effective_date(value: Any, path: str, page: str) -> str | None:
    if page not in DATED_PAGES:
        if value is not None:
            raise SiteError(f"{path}: must be null for page {page}")
        return None
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        raise SiteError(f"{path}: must be a date YYYY-MM-DD")
    try:
        dt.date.fromisoformat(value)
    except ValueError as exc:
        raise SiteError(f"{path}: must be a date YYYY-MM-DD") from exc
    return value


def _languages(value: Any) -> list[dict[str, Any]]:
    languages = _array(value, "languages", 1, 10)
    seen: set[str] = set()
    for index, language in enumerate(languages):
        where = f"languages[{index}]"
        _object(language, where, _LANGUAGE_KEYS)
        code = language["code"]
        if not isinstance(code, str) or not _LANG_RE.fullmatch(code):
            raise SiteError(f"{where}.code: must be two lowercase letters")
        if code in seen:
            raise SiteError(f"{where}.code: duplicate language {code}")
        seen.add(code)
        _string(language["name"], f"{where}.name", 1, 40)
        labels = _object(language["labels"], f"{where}.labels", LABEL_KEYS)
        for key in LABEL_KEYS:
            _string(labels[key], f"{where}.labels.{key}", 1, 60)
    return languages


def _pages(value: Any, codes: list[str]) -> list[Page]:
    pages = _array(value, "pages", 1, len(PAGES) * len(codes))
    result: dict[tuple[str, str], Page] = {}
    for index, item in enumerate(pages):
        where = f"pages[{index}]"
        _object(item, where, _PAGE_KEYS)
        page, lang = item["page"], item["lang"]
        if page not in PAGES:
            raise SiteError(f"{where}.page: must be one of {', '.join(PAGES)}")
        if lang not in codes:
            raise SiteError(f"{where}.lang: language is not listed in languages")
        if (page, lang) in result:
            raise SiteError(f"{where}: duplicate page {page} for language {lang}")
        title = _string(item["title"], f"{where}.title", 1, 200)
        effective_date = _effective_date(item["effective_date"], f"{where}.effective_date", page)
        if page == "home":
            content: Any = _home(item["content"], f"{where}.content")
        else:
            content = _string(item["content"], f"{where}.content", 1, 20000)
        result[(page, lang)] = Page(
            page, lang, title, effective_date, content, page_sha256(title, content, effective_date)
        )
    for lang in codes:
        for page in PAGES:
            if (page, lang) not in result:
                raise SiteError(f"pages: missing page {page} for language {lang}")
    return [result[(page, lang)] for lang in codes for page in PAGES]


def _decode(raw: bytes) -> Any:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        keys = [key for key, _ in pairs]
        if len(keys) != len(set(keys)):
            raise SiteError("body: duplicate keys in a JSON object")
        return dict(pairs)

    def constant(name: str) -> Any:
        raise SiteError(f"body: {name} is not valid JSON")

    try:
        return json.loads(raw.decode(), object_pairs_hook=unique, parse_constant=constant)
    except SiteError:
        raise
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        # ValueError covers JSONDecodeError and the int-digits limit; RecursionError deep nesting.
        raise SiteError("body: not valid UTF-8 JSON") from exc


def parse_site(raw: bytes) -> Site:
    body = _object(_decode(raw), "body", _TOP_KEYS)
    app_name = validate_app_name(body["app_name"])
    support_email = validate_support_email(body["support_email"])
    languages = _languages(body["languages"])
    codes = [language["code"] for language in languages]
    default_language = body["default_language"]
    if not isinstance(default_language, str) or default_language not in codes:
        raise SiteError("default_language: must be one of the codes in languages")
    pages = _pages(body["pages"], codes)
    return Site(app_name, support_email, default_language, languages, pages)


def parse_settings(raw: bytes) -> tuple[str, str]:
    body = _object(_decode(raw), "body", ("app_name", "support_email"))
    return validate_app_name(body["app_name"]), validate_support_email(body["support_email"])


# --- Storage ----------------------------------------------------------------------------------


async def load_settings(session: AsyncSession) -> Settings | None:
    row = (
        (
            await session.execute(
                text(
                    "SELECT app_name,support_email,default_language,languages,revision,updated_at "
                    "FROM crm_site WHERE id=1"
                )
            )
        )
        .mappings()
        .first()
    )
    return Settings(**row) if row is not None else None


async def load_page(session: AsyncSession, page: str, lang: str) -> Page | None:
    row = (
        (
            await session.execute(
                text(
                    "SELECT page,lang,title,effective_date,content,sha256 FROM crm_site_pages "
                    "WHERE page=:p AND lang=:l"
                ),
                {"p": page, "l": lang},
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    date = row["effective_date"].isoformat() if row["effective_date"] else None
    return Page(row["page"], row["lang"], row["title"], date, row["content"], row["sha256"])


async def _fingerprints(session: AsyncSession) -> dict[tuple[str, str], str]:
    rows = await session.execute(text("SELECT page,lang,sha256 FROM crm_site_pages"))
    return {(page, lang): digest for page, lang, digest in rows.all()}


def _digest_map(fingerprints: dict[tuple[str, str], str]) -> dict[str, str]:
    return {f"{page}/{lang}": digest for (page, lang), digest in sorted(fingerprints.items())}


async def _record(
    session: AsyncSession, event_type: str, actor: str | None, previous: Any, value: Any
) -> None:
    await session.execute(
        text(
            "INSERT INTO crm_site_changes (event_type,actor,payload) "
            "VALUES (:t,:a,CAST(:p AS jsonb))"
        ),
        {
            "t": event_type,
            "a": actor,
            "p": json.dumps({"previous": previous, "next": value}, ensure_ascii=False),
        },
    )


async def _lock(session: AsyncSession) -> None:
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtext('crm-site'))"))


async def put(session: AsyncSession, site: Site, actor: str | None) -> Settings:
    """Atomic full replacement; a repeat of the same site changes nothing."""
    await _lock(session)
    fingerprints = {(page.page, page.lang): page.sha256 for page in site.pages}
    revision = _revision(
        site.app_name,
        site.support_email,
        site.default_language,
        site.languages,
        _digest_map(fingerprints),
    )
    previous = await load_settings(session)
    if previous is not None and previous.revision == revision:
        return previous
    author = (actor or "admin")[:255]
    previous_pages = await _fingerprints(session) if previous is not None else {}
    await session.execute(text("DELETE FROM crm_site_pages"))
    for page in site.pages:
        await session.execute(
            text("""INSERT INTO crm_site_pages (page,lang,title,effective_date,content,sha256)
            VALUES (:p,:l,:t,:d,CAST(:c AS jsonb),:s)"""),
            {
                "p": page.page,
                "l": page.lang,
                "t": page.title,
                "d": dt.date.fromisoformat(page.effective_date) if page.effective_date else None,
                "c": json.dumps(page.content, ensure_ascii=False),
                "s": page.sha256,
            },
        )
    await _upsert(
        session,
        site.app_name,
        site.support_email,
        site.default_language,
        site.languages,
        revision,
        author,
    )
    await _record(
        session,
        EVENT_SITE_UPDATED,
        actor,
        previous and {"revision": previous.revision, "pages": _digest_map(previous_pages)},
        {"revision": revision, "pages": _digest_map(fingerprints)},
    )
    current = await load_settings(session)
    assert current is not None
    return current


async def put_settings(
    session: AsyncSession, app_name: str, support_email: str, actor: str | None
) -> Settings | None:
    """Rename / change the support email without touching pages; ``None`` if no site yet."""
    await _lock(session)
    previous = await load_settings(session)
    if previous is None:
        return None
    revision = _revision(
        app_name,
        support_email,
        previous.default_language,
        previous.languages,
        _digest_map(await _fingerprints(session)),
    )
    if revision == previous.revision:
        return previous
    author = (actor or "admin")[:255]
    await _upsert(
        session,
        app_name,
        support_email,
        previous.default_language,
        previous.languages,
        revision,
        author,
    )
    await _record(
        session,
        EVENT_SITE_SETTINGS_UPDATED,
        actor,
        {"revision": previous.revision},
        {"revision": revision},
    )
    current = await load_settings(session)
    assert current is not None
    return current


async def _upsert(
    session: AsyncSession,
    app_name: str,
    support_email: str,
    default_language: str,
    languages: list[dict[str, Any]],
    revision: str,
    author: str,
) -> None:
    await session.execute(
        text("""INSERT INTO crm_site (id,app_name,support_email,default_language,languages,
        revision,updated_by,updated_at) VALUES (1,:n,:e,:d,CAST(:g AS jsonb),:r,:a,
        clock_timestamp()) ON CONFLICT (id) DO UPDATE SET app_name=EXCLUDED.app_name,
        support_email=EXCLUDED.support_email,default_language=EXCLUDED.default_language,
        languages=EXCLUDED.languages,revision=EXCLUDED.revision,updated_by=EXCLUDED.updated_by,
        updated_at=EXCLUDED.updated_at"""),
        {
            "n": app_name,
            "e": support_email,
            "d": default_language,
            "g": json.dumps(languages, ensure_ascii=False),
            "r": revision,
            "a": author,
        },
    )


async def state(session: AsyncSession) -> dict[str, Any]:
    settings = await load_settings(session)
    if settings is None:
        return {"revision": None, "updated_at": None, "settings": None, "pages": []}
    fingerprints = await _fingerprints(session)
    return {
        "revision": settings.revision,
        "updated_at": iso(settings.updated_at),
        "settings": {
            "app_name": settings.app_name,
            "support_email": settings.support_email,
            "default_language": settings.default_language,
            "languages": settings.codes,
        },
        "pages": [
            {"page": page, "lang": lang, "sha256": fingerprints[(page, lang)]}
            for lang in settings.codes
            for page in PAGES
        ],
    }


def iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.UTC).isoformat().replace("+00:00", "Z")


def public_path(page: str, lang: str) -> str:
    return f"{'/' if page == 'home' else '/' + page}?lang={lang}"
