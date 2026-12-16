"""The single built-in template of the service site and its Markdown renderer.

Every value from the CRM body is escaped for the context it lands in; the template has no
JavaScript and no external resources. Markdown is parsed as CommonMark with raw HTML off, and the
support email is substituted on the token tree, so the address can never alter the markup.
"""

from __future__ import annotations

from collections.abc import Sequence
from html import escape
from typing import Any

from markdown_it import MarkdownIt
from markdown_it.common.utils import escapeHtml
from markdown_it.renderer import RendererHTML
from markdown_it.token import Token
from markdown_it.utils import EnvType, OptionsDict

from app.admin.site import CTA_URL_PREFIX, EMAIL_TOKEN, Page, Settings, public_path

CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'"
)


def _image_as_text(
    self: RendererHTML, tokens: Sequence[Token], idx: int, options: OptionsDict, env: EnvType
) -> str:
    # Images are not shown: their alt text stays in the flow as plain text.
    return escapeHtml(self.renderInlineAsText(tokens[idx].children or [], options, env))


_MD = MarkdownIt("commonmark", {"html": False}).disable("autolink")
# Accept every destination while parsing, then drop the anchor of a disallowed one: a rejected
# link keeps its text instead of turning back into the literal `[text](url)` source.
_MD.validateLink = lambda url: True  # type: ignore[method-assign]
_MD.add_render_rule("image", _image_as_text)


def _allowed_link(href: str | None) -> bool:
    lowered = (href or "").lower()
    return lowered.startswith("https://") or lowered.startswith("mailto:")


def _email_link(email: str) -> list[Token]:
    opening = Token("link_open", "a", 1)
    opening.attrSet("href", f"mailto:{email}")
    return [opening, Token("text", "", 0, content=email), Token("link_close", "a", -1)]


def _rewrite(children: list[Token], email: str) -> list[Token]:
    result: list[Token] = []
    kept: list[bool] = []
    for token in children:
        if token.type == "link_open":
            kept.append(_allowed_link(token.attrGet("href")))  # type: ignore[arg-type]
            if kept[-1]:
                result.append(token)
        elif token.type == "link_close":
            if kept.pop():
                result.append(token)
        elif token.type == "text" and not kept and EMAIL_TOKEN in token.content:
            parts = token.content.split(EMAIL_TOKEN)
            for index, part in enumerate(parts):
                if index:
                    result.extend(_email_link(email))
                if part:
                    result.append(Token("text", "", 0, content=part))
        else:
            # Inside a link (text or address) and in code the token stays literal text.
            result.append(token)
    return result


def render_markdown(source: str, email: str) -> str:
    tokens = _MD.parse(source)
    for token in tokens:
        if token.type == "inline" and token.children:
            token.children = _rewrite(token.children, email)
    html: str = _MD.renderer.render(tokens, _MD.options, {})
    return html


def _e(value: str) -> str:
    """HTML escape for text and double-quoted attributes: & < > " '."""
    return escape(value, quote=True)


_CSS = """
:root{color-scheme:light dark;--bg:#fff;--fg:#1d1d1f;--muted:#6e6e73;--line:#e5e5ea;
--card:#f5f5f7;--accent:#0066cc;--on-accent:#fff}
@media (prefers-color-scheme:dark){:root{--bg:#000;--fg:#f5f5f7;--muted:#a1a1a6;--line:#2c2c2e;
--card:#1c1c1e;--accent:#2997ff;--on-accent:#000}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);line-height:1.6;
font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
-webkit-text-size-adjust:100%;overflow-wrap:anywhere}
a{color:var(--accent)}
.wrap{max-width:960px;margin:0 auto;padding:0 20px}
header{border-bottom:1px solid var(--line)}
header .wrap{display:flex;flex-wrap:wrap;align-items:center;gap:8px 20px;padding-top:14px;
padding-bottom:14px}
.brand{font-weight:600;font-size:1.1rem;color:var(--fg);text-decoration:none;margin-right:auto}
nav ul{list-style:none;margin:0;padding:0;display:flex;flex-wrap:wrap;gap:4px 16px}
nav a{text-decoration:none}
nav a[aria-current]{color:var(--fg);font-weight:600}
.langs{display:flex;flex-wrap:wrap;gap:4px 12px;align-items:center;font-size:.9rem}
.langs span{color:var(--muted)}
main{padding-top:32px;padding-bottom:48px}
.hero{text-align:center;padding:24px 0 16px}
.hero h1{font-size:clamp(2rem,6vw,3rem);line-height:1.15;margin:0 0 12px}
.hero p{font-size:1.15rem;color:var(--muted);margin:0 auto 24px;max-width:640px}
.cta{display:inline-block;background:var(--accent);color:var(--on-accent);padding:12px 24px;
border-radius:999px;text-decoration:none;font-weight:600}
section{margin-top:48px}
h2{font-size:1.5rem;margin:0 0 16px}
h3{font-size:1.05rem;margin:0 0 4px}
.steps{padding-left:1.4em}
.steps li{margin-bottom:16px}
.grid{list-style:none;padding:0;margin:0;display:grid;gap:16px;
grid-template-columns:repeat(auto-fill,minmax(240px,1fr))}
.grid li{background:var(--card);border-radius:14px;padding:18px}
.grid p,.steps p,.faq dd{margin:0;color:var(--muted);white-space:pre-line}
.faq dt{font-weight:600;margin-top:16px}
.faq dd{margin-left:0}
article{max-width:760px}
article h1{font-size:clamp(1.7rem,5vw,2.4rem);line-height:1.2;margin:0 0 8px}
.date{color:var(--muted);margin:0 0 24px}
.md h1,.md h2,.md h3{line-height:1.3;margin:28px 0 8px}
.md blockquote{margin:0;padding-left:16px;border-left:3px solid var(--line);color:var(--muted)}
.md pre{overflow-x:auto;background:var(--card);padding:12px;border-radius:8px}
.md code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.9em}
footer{border-top:1px solid var(--line);color:var(--muted);font-size:.9rem}
footer .wrap{padding-top:20px;padding-bottom:28px}
footer p{margin:8px 0 0}
""".replace("\n", "")


_HEADER_PAGES = ("home", "support", "privacy", "terms")
_FOOTER_PAGES = ("privacy", "terms", "support")


def _nav(labels: dict[str, str], lang: str, current: str, keys: Sequence[str]) -> str:
    items = []
    for page in keys:
        mark = ' aria-current="page"' if page == current else ""
        href = _e(public_path(page, lang))
        items.append(f'<li><a href="{href}"{mark}>{_e(labels["nav_" + page])}</a></li>')
    return f"<nav><ul>{''.join(items)}</ul></nav>"


def _switcher(settings: Settings, page: str, lang: str, labels: dict[str, str]) -> str:
    if len(settings.languages) < 2:
        return ""
    links = []
    for language in settings.languages:
        code = language["code"]
        mark = ' aria-current="true"' if code == lang else ""
        links.append(
            f'<a href="{_e(public_path(page, code))}" hreflang="{_e(code)}" lang="{_e(code)}"'
            f"{mark}>{_e(language['name'])}</a>"
        )
    label = _e(labels["language"])
    return f'<nav class="langs" aria-label="{label}"><span>{label}</span>{"".join(links)}</nav>'


def _cards(items: list[dict[str, str]]) -> str:
    return "".join(
        f"<li><h3>{_e(item['title'])}</h3><p>{_e(item['text'])}</p></li>" for item in items
    )


def _home(content: dict[str, Any], labels: dict[str, str]) -> str:
    hero = content["hero"]
    parts = [f"<section class=\"hero\"><h1>{_e(hero['title'])}</h1><p>{_e(hero['subtitle'])}</p>"]
    cta = content["cta"]
    if cta is not None and cta["url"].startswith(CTA_URL_PREFIX):
        parts.append(f'<a class="cta" href="{_e(cta["url"])}">{_e(cta["label"])}</a>')
    parts.append("</section>")
    sections = (
        ("how_it_works", "ol", "steps", _cards(content["steps"])),
        ("features", "ul", "grid", _cards(content["features"])),
        (
            "faq",
            "dl",
            "faq",
            "".join(
                f"<dt>{_e(item['question'])}</dt><dd>{_e(item['answer'])}</dd>"
                for item in content["faq"]
            ),
        ),
    )
    for label, tag, css, inner in sections:
        # An empty list is not shown at all.
        if inner:
            heading = f"<h2>{_e(labels[label])}</h2>"
            parts.append(f'<section>{heading}<{tag} class="{css}">{inner}</{tag}></section>')
    return "".join(parts)


def _document(page: Page, labels: dict[str, str], email: str) -> str:
    date = ""
    if page.effective_date is not None:
        value = _e(page.effective_date)
        date = (
            f'<p class="date">{_e(labels["effective_date"])}: '
            f'<time datetime="{value}">{value}</time></p>'
        )
    body = render_markdown(page.content, email)
    return f'<article><h1>{_e(page.title)}</h1>{date}<div class="md">{body}</div></article>'


def render_page(settings: Settings, page: Page, *, base_url: str, year: int) -> str:
    """The complete HTML document of one page in one language.

    ``base_url`` is ``https://<SERVICE_DOMAIN>`` or empty: hreflang links never take the host
    from the request, so a forged Host header cannot reach a cached page.
    """
    lang = page.lang
    labels = settings.language(lang)["labels"]
    app_name = _e(settings.app_name)
    email = settings.support_email
    alternates = "".join(
        f'<link rel="alternate" hreflang="{_e(code)}" '
        f'href="{_e(base_url + public_path(page.page, code))}">'
        for code in settings.codes
    )
    description = ""
    if page.page == "home":
        subtitle = _e(page.content["hero"]["subtitle"])
        description = f'<meta name="description" content="{subtitle}">'
        main = _home(page.content, labels)
    else:
        main = _document(page, labels, email)
    mail = _e(f"mailto:{email}")
    return (
        f'<!DOCTYPE html><html lang="{_e(lang)}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{_e(page.title)} — {app_name}</title>{description}{alternates}"
        f"<style>{_CSS}</style></head><body>"
        f'<header><div class="wrap"><a class="brand" href="{_e(public_path("home", lang))}">'
        f"{app_name}</a>"
        f"{_nav(labels, lang, page.page, _HEADER_PAGES)}"
        f"{_switcher(settings, page.page, lang, labels)}</div></header>"
        f'<main class="wrap">{main}</main>'
        f'<footer><div class="wrap">{_nav(labels, lang, page.page, _FOOTER_PAGES)}'
        f'<p>{_e(labels["contact"])}: <a href="{mail}">{_e(email)}</a></p>'
        f"<p>© {year} {app_name}</p></div></footer></body></html>"
    )
