"""Service site (admin API v1.12): canonical JSON, validation, Markdown, template escaping."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from collections.abc import Callable
from html.parser import HTMLParser
from typing import Any

import pytest

from app.admin.site import (
    Page,
    Settings,
    SiteError,
    canonical_json,
    page_sha256,
    parse_settings,
    parse_site,
)
from app.admin.site_render import render_markdown, render_page
from tests.site_bodies import find, labels, site_body

EMAIL = "support@example.com"

# The reference pairs of the contract (§12.2), as JSON text exactly as the table shows them.
REFERENCE = [
    (
        '{"title": "Политика конфиденциальности", "content": "## 1. Какие данные\\nПишите на '
        '{{support_email}}.", "effective_date": "2026-12-14"}',
        "c90fe53b231ee9205550ab8e6e1141238eb86334c86ceb0355fb6153a7c6df3a",
    ),
    (
        '{"title": "サポート", "content": "お問い合わせ：{{support_email}}\\n\\n- 購入の復元", '
        '"effective_date": null}',
        "51c88702b3fc7a2a1f7b2181c6bd2611c5ca74c0e805452fcd32d0581243b0fe",
    ),
    (
        '{"title": "Moviraq", "content": {"hero": {"title": "Notes \\"AI\\"", "subtitle": '
        '"Tab\\there"}, "cta": null, "steps": [{"title": "Open", "text": "Tap ✨"}], "features": '
        '[], "faq": [{"question": "Q?", "answer": "A\\\\B"}]}, "effective_date": null}',
        "767e3033a471a0926ebed5ea9366d0bb24072c85446e90ad9121f6b3d1cc213e",
    ),
]


@pytest.mark.parametrize(("document", "digest"), REFERENCE)
def test_reference_fingerprints(document: str, digest: str) -> None:
    value = json.loads(document)
    assert hashlib.sha256(canonical_json(value)).hexdigest() == digest
    assert page_sha256(value["title"], value["content"], value["effective_date"]) == digest


def test_canonical_json_byte_form() -> None:
    value = {"b": [1, None, "a/b"], "a": {"z": '\x1f\x7f\t\n"\\', "é": "✨"}}
    assert canonical_json(value) == (
        '{"a":{"z":"\\u001f\x7f\\t\\n\\"\\\\","é":"✨"},"b":[1,null,"a/b"]}'.encode()
    )


def test_fingerprint_ignores_key_order_and_covers_every_field() -> None:
    base = page_sha256("T", {"b": "1", "a": "2"}, None)
    assert base == page_sha256("T", {"a": "2", "b": "1"}, None)
    assert base != page_sha256("T ", {"a": "2", "b": "1"}, None)
    assert base != page_sha256("T", {"a": "2", "b": "1"}, "2026-12-14")


# --- Validation -------------------------------------------------------------------------------


def raw(body: Any) -> bytes:
    return json.dumps(body, ensure_ascii=False).encode()


def test_valid_body_is_normalised_with_fingerprints() -> None:
    body = site_body(("en", "de"), default="de")
    site = parse_site(raw(body))
    assert (site.app_name, site.support_email, site.default_language) == (
        "Moviraq",
        EMAIL,
        "de",
    )
    assert [(p.page, p.lang) for p in site.pages] == [
        (page, lang) for lang in ("en", "de") for page in ("home", "privacy", "terms", "support")
    ]
    privacy = find(body, "privacy")
    assert site.pages[1].sha256 == page_sha256(
        privacy["title"], privacy["content"], privacy["effective_date"]
    )


def test_upper_bounds_are_accepted() -> None:
    body = site_body()
    body["app_name"] = "A" * 64
    body["support_email"] = "a" * 64 + "@" + ".".join(["b" * 63] * 2) + ".com"
    codes = [chr(97 + i) * 2 for i in range(10)]
    body["languages"] = [{"code": c, "name": "N" * 40, "labels": labels()} for c in codes]
    body["default_language"] = "jj"
    template = body["pages"]
    body["pages"] = [{**page, "lang": code} for code in codes for page in template]
    home = find(body, "home", "aa")["content"]
    home["hero"] = {"title": "T" * 120, "subtitle": "S" * 300}
    home["cta"]["label"] = "L" * 40
    home["cta"]["url"] = "https://apps.apple.com/" + "x" * (2048 - 23)
    home["steps"] = [{"title": "t" * 80, "text": "x" * 300}] * 6
    home["features"] = [{"title": "t", "text": "x"}] * 12
    home["faq"] = [{"question": "q" * 200, "answer": "a" * 1000}] * 12
    find(body, "terms", "bb")["content"] = "x" * 20000
    find(body, "terms", "bb")["title"] = "x" * 200
    assert len(parse_site(raw(body)).pages) == 40


def set_home(path: str, value: Any) -> Callable[[dict[str, Any]], None]:
    def apply(body: dict[str, Any]) -> None:
        target = find(body, "home")["content"]
        *parents, last = path.split(".")
        for key in parents:
            target = target[key]
        target[last] = value

    return apply


def drop_home(key: str) -> Callable[[dict[str, Any]], None]:
    return lambda body: find(body, "home")["content"].pop(key)


def set_page(page: str, key: str, value: Any) -> Callable[[dict[str, Any]], None]:
    return lambda body: find(body, page).__setitem__(key, value)


def set_labels(change: Callable[[dict[str, Any]], None]) -> Callable[[dict[str, Any]], None]:
    return lambda body: change(body["languages"][0]["labels"])


def second_language(body: dict[str, Any]) -> None:
    body["languages"].append({"code": "de", "name": "Deutsch", "labels": labels()})


INVALID: dict[str, Callable[[dict[str, Any]], None]] = {
    "extra top-level key": lambda b: b.__setitem__("theme", "dark"),
    "missing top-level key": lambda b: b.pop("default_language"),
    "app_name empty": lambda b: b.__setitem__("app_name", ""),
    "app_name 65": lambda b: b.__setitem__("app_name", "A" * 65),
    "app_name U+001F": lambda b: b.__setitem__("app_name", "A\x1fB"),
    "app_name newline": lambda b: b.__setitem__("app_name", "A\nB"),
    "app_name U+007F": lambda b: b.__setitem__("app_name", "A\x7f"),
    "app_name number": lambda b: b.__setitem__("app_name", 5),
    "email without @": lambda b: b.__setitem__("support_email", "support.example.com"),
    "email without dot": lambda b: b.__setitem__("support_email", "a@localhost"),
    "email with quote": lambda b: b.__setitem__("support_email", 'a"b@example.com'),
    "email with tag": lambda b: b.__setitem__("support_email", "<b>@example.com"),
    "email hyphen label": lambda b: b.__setitem__("support_email", "a@-example.com"),
    "email local 65": lambda b: b.__setitem__("support_email", "a" * 65 + "@example.com"),
    "email 255": lambda b: b.__setitem__("support_email", "a@" + "b." * 125 + "com"),
    "email trailing newline": lambda b: b.__setitem__("support_email", EMAIL + "\n"),
    "languages empty": lambda b: b.__setitem__("languages", []),
    "languages 11": lambda b: b.__setitem__(
        "languages",
        [{"code": chr(97 + i) * 2, "name": "N", "labels": labels()} for i in range(11)],
    ),
    "code uppercase": lambda b: b["languages"][0].__setitem__("code", "EN"),
    "code three letters": lambda b: b["languages"][0].__setitem__("code", "eng"),
    "code duplicate": lambda b: b["languages"].append(dict(b["languages"][0])),
    "default not listed": lambda b: b.__setitem__("default_language", "de"),
    "name empty": lambda b: b["languages"][0].__setitem__("name", ""),
    "name 41": lambda b: b["languages"][0].__setitem__("name", "N" * 41),
    "language extra key": lambda b: b["languages"][0].__setitem__("rtl", False),
    "labels missing key": set_labels(lambda labels: labels.pop("contact")),
    "labels extra key": set_labels(lambda labels: labels.__setitem__("blog", "Blog")),
    "label empty": set_labels(lambda labels: labels.__setitem__("faq", "")),
    "label 61": set_labels(lambda labels: labels.__setitem__("faq", "F" * 61)),
    "label number": set_labels(lambda labels: labels.__setitem__("faq", 1)),
    "page missing": lambda b: b["pages"].pop(),
    "page duplicate": lambda b: b["pages"].append(dict(b["pages"][1])),
    "page unknown": set_page("support", "page", "faq"),
    "pages of an unlisted language": lambda b: b["pages"].extend(
        {**page, "lang": "de"} for page in list(b["pages"])
    ),
    "language without pages": second_language,
    "page extra key": set_page("terms", "slug", "terms"),
    "page missing key": lambda b: find(b, "support").pop("effective_date"),
    "title empty": set_page("terms", "title", ""),
    "title 201": set_page("terms", "title", "T" * 201),
    "privacy date null": set_page("privacy", "effective_date", None),
    "terms date invalid": set_page("terms", "effective_date", "2026-02-30"),
    "terms date compact": set_page("terms", "effective_date", "20261214"),
    "terms date with time": set_page("terms", "effective_date", "2026-12-14T00:00:00"),
    "home date set": set_page("home", "effective_date", "2026-12-14"),
    "support date set": set_page("support", "effective_date", "2026-12-14"),
    "markdown empty": set_page("terms", "content", ""),
    "markdown 20001": set_page("terms", "content", "x" * 20001),
    "markdown object": set_page("privacy", "content", {"text": "x"}),
    "home string": set_page("home", "content", "## Home"),
    "home extra key": set_home("testimonials", []),
    "home missing cta": drop_home("cta"),
    "home missing steps": drop_home("steps"),
    "hero title 121": set_home("hero.title", "T" * 121),
    "hero subtitle empty": set_home("hero.subtitle", ""),
    "hero extra key": set_home("hero.image", "x"),
    "cta http": set_home("cta.url", "http://apps.apple.com/app/id1"),
    "cta other host": set_home("cta.url", "https://apps.apple.com.evil.test/app"),
    "cta javascript": set_home("cta.url", "javascript:alert(1)"),
    "cta url 2049": set_home("cta.url", "https://apps.apple.com/" + "x" * 2026),
    "cta label 41": set_home("cta.label", "L" * 41),
    "cta label missing": lambda b: find(b, "home")["content"]["cta"].pop("label"),
    "steps 7": set_home("steps", [{"title": "t", "text": "x"}] * 7),
    "features 13": set_home("features", [{"title": "t", "text": "x"}] * 13),
    "faq 13": set_home("faq", [{"question": "q", "answer": "a"}] * 13),
    "step text 301": set_home("steps", [{"title": "t", "text": "x" * 301}]),
    "feature title 81": set_home("features", [{"title": "t" * 81, "text": "x"}]),
    "faq answer 1001": set_home("faq", [{"question": "q", "answer": "a" * 1001}]),
    "faq question 201": set_home("faq", [{"question": "q" * 201, "answer": "a"}]),
    "step extra key": set_home("steps", [{"title": "t", "text": "x", "icon": "i"}]),
    "step value number": set_home("steps", [{"title": "t", "text": 1}]),
    "steps object": set_home("steps", {"title": "t", "text": "x"}),
    "NUL in markdown": set_page("terms", "content", "a\x00b"),
    "lone surrogate": set_page("terms", "title", "\ud800"),
}


@pytest.mark.parametrize("case", sorted(INVALID))
def test_every_rule_is_enforced(case: str) -> None:
    body = site_body()
    INVALID[case](body)
    with pytest.raises(SiteError) as error:
        parse_site(json.dumps(body, ensure_ascii=True).encode())
    assert str(error.value)


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"not json",
        b"[]",
        b'{"app_name": NaN}',
        b"\xff\xfe{}",
        b'{"app_name":"a","app_name":"b"}',
        "\ufeff{}".encode(),
    ],
)
def test_malformed_bodies(payload: bytes) -> None:
    with pytest.raises(SiteError):
        parse_site(payload)


def test_settings_body() -> None:
    assert parse_settings(raw({"app_name": "New", "support_email": "help@example.org"})) == (
        "New",
        "help@example.org",
    )
    for body in (
        {"app_name": "New"},
        {"app_name": "", "support_email": EMAIL},
        {"app_name": "New", "support_email": "bad"},
        {"app_name": "New", "support_email": EMAIL, "default_language": "en"},
    ):
        with pytest.raises(SiteError):
            parse_settings(raw(body))


# ADR-252 §12.1: bodies the decoder once turned into a 500 keep a 422 with their own message.
@pytest.mark.parametrize("parse", [parse_site, parse_settings], ids=["site", "settings"])
@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (b"[" * 200_000, "body: not valid UTF-8 JSON"),
        (b'{"a": ' + b"1" * 5000 + b"}", "body: not valid UTF-8 JSON"),
        (b'{"app_name":"a","app_name":"b"}', "body: duplicate keys in a JSON object"),
        (b'{"app_name": NaN}', "body: NaN is not valid JSON"),
    ],
    ids=["deep nesting", "integer past 4300 digits", "duplicate key", "NaN"],
)
def test_hostile_bodies_are_site_errors(
    parse: Callable[[bytes], Any], payload: bytes, message: str
) -> None:
    with pytest.raises(SiteError) as error:
        parse(payload)
    assert str(error.value) == message


@pytest.mark.parametrize("parse", [parse_site, parse_settings], ids=["site", "settings"])
def test_lone_surrogate_key_is_escaped_in_the_message(parse: Callable[[bytes], Any]) -> None:
    body: dict[str, Any] = (
        site_body() if parse is parse_site else {"app_name": "New", "support_email": EMAIL}
    )
    body["\ud800"] = 1
    with pytest.raises(SiteError) as error:
        parse(json.dumps(body).encode())
    message = str(error.value)
    assert message == "body: unknown keys \\ud800"
    assert message.encode() == b"body: unknown keys \\ud800"


# --- Markdown ---------------------------------------------------------------------------------


def test_email_is_linked_in_text_only() -> None:
    html = render_markdown(
        "Write {{support_email}} or {{support_email}}.\n\n"
        "[ask {{support_email}}](mailto:{{support_email}}) `{{support_email}}`\n\n"
        "    {{support_email}} in a code block",
        EMAIL,
    )
    link = f'<a href="mailto:{EMAIL}">{EMAIL}</a>'
    assert f"<p>Write {link} or {link}.</p>" in html
    assert '<a href="mailto:%7B%7Bsupport_email%7D%7D">ask {{support_email}}</a>' in html
    assert "<code>{{support_email}}</code>" in html
    assert "<pre><code>{{support_email}} in a code block" in html
    assert html.count(link) == 2


def test_email_cannot_change_markup() -> None:
    # Substitution happens after parsing: Markdown characters of the address stay literal.
    email = "a_b*c*_[x](https://e.test)@example.com"
    html = render_markdown("Mail {{support_email}}", email)
    assert "<em>" not in html and 'e.test"' not in html
    assert f'<a href="mailto:{email}">{email}</a>' in html
    hostile = 'x"><script>alert(1)</script>@example.com'
    escaped = render_markdown("{{support_email}}", hostile)
    assert "<script>" not in escaped and "&quot;&gt;&lt;script&gt;" in escaped


def test_links_are_limited_to_https_and_mailto() -> None:
    html = render_markdown(
        "[ok](https://example.com/a?b=1) [mail](mailto:a@example.com) [js](javascript:alert(1)) "
        "[JS](JavaScript:alert(1)) [data](data:text/html;base64,PHNjcmlwdD4=) "
        "[http](http://example.com) [rel](/admin) [vb](vbscript:x)",
        EMAIL,
    )
    assert '<a href="https://example.com/a?b=1">ok</a>' in html
    assert '<a href="mailto:a@example.com">mail</a>' in html
    assert html.count("<a ") == 2
    for text in ("js", "JS", "data", "http", "rel", "vb"):
        assert f" {text} " in html or f" {text}</p>" in html
    assert "javascript" not in html.lower() and "data:" not in html


def test_html_images_autolinks_are_text() -> None:
    html = render_markdown(
        '<script>alert(1)</script>\n\n<img src=x onerror="alert(1)">\n\n'
        "![logo *alt*](https://example.com/logo.png)\n\n<https://example.com> https://example.org",
        EMAIL,
    )
    assert "<script>" not in html and "<img" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<p>logo alt</p>" in html
    assert "&lt;https://example.com&gt;" in html and "<a" not in html


def test_commonmark_structure() -> None:
    html = render_markdown("## 1. Data\n\n- one\n- **two**\n\n> quote\n\n*em*", EMAIL)
    assert "<h2>1. Data</h2>" in html
    assert "<li><strong>two</strong></li>" in html
    assert "<blockquote>" in html and "<em>em</em>" in html


# --- Template ---------------------------------------------------------------------------------

PAYLOAD = '<script>alert("x")</script>\'&'
ESCAPED = "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;&#x27;&amp;"
ALLOWED_TAGS = {
    "html", "head", "meta", "title", "link", "style", "body", "header", "nav", "ul", "li", "a",
    "span", "main", "section", "h1", "h2", "h3", "p", "ol", "dl", "dt", "dd", "article", "time",
    "div", "footer", "strong", "em", "blockquote", "code", "pre",
}  # fmt: skip


class Collector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, dict(attrs)))


def parsed(html: str) -> list[tuple[str, dict[str, str | None]]]:
    collector = Collector()
    collector.feed(html)
    return collector.tags


def stored(body: dict[str, Any]) -> tuple[Settings, dict[tuple[str, str], Page]]:
    site = parse_site(raw(body))
    settings = Settings(
        site.app_name,
        site.support_email,
        site.default_language,
        site.languages,
        "rev-1",
        dt.datetime(2026, 12, 14, tzinfo=dt.UTC),
    )
    return settings, {(p.page, p.lang): p for p in site.pages}


def render(body: dict[str, Any], page: str, lang: str = "en", base_url: str = "") -> str:
    settings, pages = stored(body)
    return render_page(settings, pages[(page, lang)], base_url=base_url, year=2026)


def hostile_body() -> dict[str, Any]:
    body = site_body(("en", "de"))
    body["app_name"] = PAYLOAD
    for language in body["languages"]:
        language["name"] = PAYLOAD
        language["labels"] = {key: PAYLOAD for key in language["labels"]}
    for page in body["pages"]:
        page["title"] = PAYLOAD
        if page["page"] == "home":
            page["content"] = {
                "hero": {"title": PAYLOAD, "subtitle": PAYLOAD},
                "cta": {"label": PAYLOAD, "url": 'https://apps.apple.com/app/id1"><script>'},
                "steps": [{"title": PAYLOAD, "text": PAYLOAD}],
                "features": [{"title": PAYLOAD, "text": PAYLOAD}],
                "faq": [{"question": PAYLOAD, "answer": PAYLOAD}],
            }
        else:
            page["content"] = f"{PAYLOAD}\n\n## {PAYLOAD}\n\n[{PAYLOAD}](https://e.test/{PAYLOAD})"
    return body


@pytest.mark.parametrize("page", ["home", "privacy", "terms", "support"])
def test_every_field_is_escaped(page: str) -> None:
    html = render(hostile_body(), page)
    assert "<script" not in html.lower()
    tags = parsed(html)
    assert {tag for tag, _ in tags} <= ALLOWED_TAGS
    assert all(not name.startswith("on") for _, attrs in tags for name in attrs)
    # Text: title, app name, labels, language names, page content.
    assert f"<title>{ESCAPED} — {ESCAPED}</title>" in html
    assert f'class="brand" href="/?lang=en">{ESCAPED}</a>' in html
    assert f'aria-label="{ESCAPED}"><span>{ESCAPED}</span>' in html
    assert html.count(ESCAPED) >= 10
    if page == "home":
        assert f'<meta name="description" content="{ESCAPED}">' in html
        cta = next(attrs for tag, attrs in tags if tag == "a" and attrs.get("class") == "cta")
        assert cta["href"] == 'https://apps.apple.com/app/id1"><script>'
    else:
        assert f"<h1>{ESCAPED}</h1>" in html


def test_attribute_values_survive_parsing() -> None:
    body = site_body(("en", "de"))
    body["app_name"] = 'Say "hi" & <go>'
    find(body, "home")["content"]["hero"]["subtitle"] = 'It\'s "quoted" <b>'
    tags = parsed(render(body, "home"))
    meta = next(attrs for tag, attrs in tags if attrs.get("name") == "description")
    assert meta["content"] == 'It\'s "quoted" <b>'


def test_home_page() -> None:
    body = site_body()
    html = render(body, "home")
    assert html.startswith('<!DOCTYPE html><html lang="en">')
    assert '<meta name="viewport" content="width=device-width,initial-scale=1">' in html
    assert "<title>Moviraq — Moviraq</title>" in html
    assert (
        '<a class="cta" href="https://apps.apple.com/app/id123">Download on the App Store' in html
    )
    assert "<h2>How it works</h2><ol" in html and "<h2>Features</h2>" in html
    assert "<dt>Is it free?</dt><dd>Yes</dd>" in html
    assert "prefers-color-scheme:dark" in html
    assert "<script" not in html and "src=" not in html and "@import" not in html
    home = find(body, "home")["content"]
    home.update(cta=None, steps=[], features=[], faq=[])
    bare = render(body, "home")
    assert 'class="cta"' not in bare
    assert "How it works" not in bare.split("<main")[1] and "<dl" not in bare


def test_document_pages() -> None:
    body = site_body()
    privacy = render(body, "privacy")
    assert "<h1>Privacy Policy en</h1>" in privacy
    assert (
        '<p class="date">Effective date: <time datetime="2026-12-14">2026-12-14</time>' in privacy
    )
    assert f'Write to <a href="mailto:{EMAIL}">{EMAIL}</a>.' in privacy
    support = render(body, "support")
    assert "Effective date" not in support.split("<main")[1].split("</main>")[0]
    assert "<li>Restore purchases</li>" in support


def test_header_footer_and_navigation() -> None:
    html = render(site_body(), "terms")
    nav = [attrs["href"] for tag, attrs in parsed(html) if tag == "a"]
    assert nav[:5] == [
        "/?lang=en",
        "/?lang=en",
        "/support?lang=en",
        "/privacy?lang=en",
        "/terms?lang=en",
    ]
    assert '<a href="/terms?lang=en" aria-current="page">Terms</a>' in html
    footer = html.split("<footer")[1]
    assert (
        "/privacy?lang=en" in footer and "/terms?lang=en" in footer and "/support?lang=en" in footer
    )
    assert f'Contact: <a href="mailto:{EMAIL}">{EMAIL}</a>' in footer
    assert "© 2026 Moviraq" in footer


def test_language_switcher_only_with_several_languages() -> None:
    single = render(site_body(), "privacy")
    assert 'class="langs"' not in single
    assert single.count('rel="alternate"') == 1
    body = site_body(("en", "de", "ja"))
    html = render(body, "privacy", "de", base_url="https://api.example.test")
    switcher = html.split('<nav class="langs"')[1].split("</nav>")[0]
    assert 'aria-label="Language"><span>Language</span>' in switcher
    assert '<a href="/privacy?lang=en" hreflang="en" lang="en">English</a>' in switcher
    assert '<a href="/privacy?lang=de" hreflang="de" lang="de" aria-current="true">Deutsch</a>' in (
        switcher
    )
    assert '<a href="/privacy?lang=ja" hreflang="ja" lang="ja">日本語</a>' in switcher
    for code in ("en", "de", "ja"):
        assert (
            f'<link rel="alternate" hreflang="{code}" '
            f'href="https://api.example.test/privacy?lang={code}">'
        ) in html
    assert '<html lang="de">' in html


# --- Contract §12.1 / §12.7 additions ---------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        b'{"app_name": Infinity}',
        b'{"app_name": -Infinity}',
        b'{"app_name": "a\\u0000b"}',
        b'{"app_name": "\\ud800"}',
        b'{"app_name": "a", "support_email": "a@b.co", "app_name": "a"}',
    ],
)
def test_strict_json_is_enforced(payload: bytes) -> None:
    with pytest.raises(SiteError):
        parse_site(payload)


def _raw_with(body: dict[str, Any], marker: str, fragment: str) -> bytes:
    # Inject a JSON escape the serializer would never produce from a Python value.
    return json.dumps(body).replace(json.dumps(marker), fragment).encode()


@pytest.mark.parametrize("fragment", ['"\\ud800"', '"a\\u0000"', '"\\udfff x"'])
def test_bad_string_escapes_anywhere_in_the_body(fragment: str) -> None:
    for place in ("faq", "title", "name"):
        body = site_body()
        if place == "faq":
            find(body, "home")["content"]["faq"][0]["answer"] = "MARK"
        elif place == "title":
            find(body, "support")["title"] = "MARK"
        else:
            body["languages"][0]["name"] = "MARK"
        with pytest.raises(SiteError):
            parse_site(_raw_with(body, "MARK", fragment))


UNKNOWN_KEY_AT: dict[str, Callable[[dict[str, Any]], None]] = {
    "top": lambda b: b.__setitem__("x", 1),
    "language": lambda b: b["languages"][0].__setitem__("x", 1),
    "labels": lambda b: b["languages"][0]["labels"].__setitem__("x", "y"),
    "page": lambda b: find(b, "privacy").__setitem__("x", 1),
    "home": lambda b: find(b, "home")["content"].__setitem__("x", 1),
    "hero": lambda b: find(b, "home")["content"]["hero"].__setitem__("x", "y"),
    "cta": lambda b: find(b, "home")["content"]["cta"].__setitem__("x", "y"),
    "step": lambda b: find(b, "home")["content"]["steps"][0].__setitem__("x", "y"),
    "feature": lambda b: find(b, "home")["content"]["features"][0].__setitem__("x", "y"),
    "faq": lambda b: find(b, "home")["content"]["faq"][0].__setitem__("x", "y"),
}


@pytest.mark.parametrize("level", sorted(UNKNOWN_KEY_AT))
def test_unknown_key_on_every_level(level: str) -> None:
    body = site_body()
    UNKNOWN_KEY_AT[level](body)
    with pytest.raises(SiteError, match="unknown keys x"):
        parse_site(raw(body))


def test_missing_effective_date_and_cta_keys() -> None:
    body = site_body()
    find(body, "home").pop("effective_date")
    with pytest.raises(SiteError, match="missing keys effective_date"):
        parse_site(raw(body))
    body = site_body()
    find(body, "home")["content"].pop("cta")
    with pytest.raises(SiteError, match="missing keys cta"):
        parse_site(raw(body))


# Lengths are code points: an emoji outside the BMP is 1 (2 UTF-16 units, 4 bytes), CJK is 1 (3).
@pytest.mark.parametrize("char", ["✨", "😀", "漢"])
def test_lengths_count_code_points(char: str) -> None:
    body = site_body()
    body["app_name"] = char * 64
    find(body, "home")["content"]["hero"]["title"] = char * 120
    find(body, "terms")["content"] = char * 20000
    body["languages"][0]["labels"]["faq"] = char * 60
    assert parse_site(raw(body)).app_name == char * 64
    for apply in (
        lambda b: b.__setitem__("app_name", char * 65),
        lambda b: find(b, "home")["content"]["hero"].__setitem__("title", char * 121),
        lambda b: find(b, "terms").__setitem__("content", char * 20001),
        lambda b: b["languages"][0]["labels"].__setitem__("faq", char * 61),
    ):
        over = site_body()
        apply(over)
        with pytest.raises(SiteError, match="length must be"):
            parse_site(raw(over))


def test_support_email_is_kept_as_sent() -> None:
    body = site_body()
    body["support_email"] = "Help.Desk+App@Example.COM"
    assert parse_site(raw(body)).support_email == "Help.Desk+App@Example.COM"


def test_https_without_slashes_is_text() -> None:
    html = render_markdown("[a](https:example.com) [b](HTTPS://example.com/x)", EMAIL)
    assert '<a href="HTTPS://example.com/x">b</a>' in html
    assert html.count("<a ") == 1 and " a " in html.replace("<p>", " ")


def test_footer_labels_are_nav_labels() -> None:
    body = site_body()
    body["languages"][0]["labels"].update(
        nav_privacy="PP label", nav_terms="TOU label", nav_support="Help label"
    )
    footer = render(body, "home").split("<footer")[1]
    assert '<a href="/privacy?lang=en">PP label</a>' in footer
    assert '<a href="/terms?lang=en">TOU label</a>' in footer
    assert '<a href="/support?lang=en">Help label</a>' in footer


def test_iso_is_utc_with_z() -> None:
    from app.admin.site import iso

    moment = dt.datetime(2026, 12, 14, 17, 0, tzinfo=dt.timezone(dt.timedelta(hours=7)))
    assert iso(moment) == "2026-12-14T10:00:00Z"


# --- Regressions: hostile bodies give a 422 text, never a crash -------------------------------


def test_duplicate_key_and_nan_have_their_own_texts() -> None:
    with pytest.raises(SiteError) as duplicate:
        parse_site(b'{"app_name":"a","app_name":"b"}')
    assert str(duplicate.value) == "body: duplicate keys in a JSON object"
    for constant in ("NaN", "Infinity", "-Infinity"):
        with pytest.raises(SiteError) as error:
            parse_site(f'{{"app_name": {constant}}}'.encode())
        assert str(error.value) == f"body: {constant} is not valid JSON"


@pytest.mark.parametrize(
    "payload",
    [b"[" * 200_000, b'{"app_name": ' + b"1" * 5000 + b"}"],
    ids=["deep-nesting", "int-5000-digits"],
)
def test_parser_limits_are_a_contract_error(payload: bytes) -> None:
    with pytest.raises(SiteError) as error:
        parse_site(payload)
    assert str(error.value) == "body: not valid UTF-8 JSON"


def test_lone_surrogate_unknown_key_is_reported_in_ascii() -> None:
    raw_body = json.dumps(site_body())[:-1] + ', "\\ud800": 1}'
    with pytest.raises(SiteError) as error:
        parse_site(raw_body.encode())
    message = str(error.value)
    assert message == "body: unknown keys \\ud800"
    message.encode()  # serialisable: no lone surrogate leaks into the response text
