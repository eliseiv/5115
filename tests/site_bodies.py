"""Valid ``PUT {P}/site`` bodies (admin API v1.12) for unit and integration tests."""

from __future__ import annotations

import copy
from typing import Any

LANGUAGE_NAMES = {"en": "English", "de": "Deutsch", "ja": "日本語"}


def labels(suffix: str = "") -> dict[str, str]:
    return {
        "nav_home": f"Overview{suffix}",
        "nav_support": f"Support{suffix}",
        "nav_privacy": f"Privacy{suffix}",
        "nav_terms": f"Terms{suffix}",
        "how_it_works": f"How it works{suffix}",
        "features": f"Features{suffix}",
        "faq": f"FAQ{suffix}",
        "effective_date": f"Effective date{suffix}",
        "contact": f"Contact{suffix}",
        "language": f"Language{suffix}",
    }


def home(lang: str = "en") -> dict[str, Any]:
    return {
        "hero": {"title": f"Moviraq {lang}", "subtitle": f"Edit movies ({lang})"},
        "cta": {"label": "Download on the App Store", "url": "https://apps.apple.com/app/id123"},
        "steps": [{"title": "Open", "text": "Open the app"}],
        "features": [{"title": "Fast", "text": "Edits in seconds"}],
        "faq": [{"question": "Is it free?", "answer": "Yes"}],
    }


def pages(lang: str) -> list[dict[str, Any]]:
    return [
        {
            "page": "home",
            "lang": lang,
            "title": "Moviraq",
            "effective_date": None,
            "content": home(lang),
        },
        {
            "page": "privacy",
            "lang": lang,
            "title": f"Privacy Policy {lang}",
            "effective_date": "2026-12-14",
            "content": f"## 1. Information we collect ({lang})\n\nWrite to {{{{support_email}}}}.",
        },
        {
            "page": "terms",
            "lang": lang,
            "title": f"Terms of Use {lang}",
            "effective_date": "2026-12-14",
            "content": f"## 1. Terms ({lang})\n\nText.",
        },
        {
            "page": "support",
            "lang": lang,
            "title": f"Support {lang}",
            "effective_date": None,
            "content": "Write to {{support_email}}.\n\n- Restore purchases",
        },
    ]


def site_body(langs: tuple[str, ...] = ("en",), default: str | None = None) -> dict[str, Any]:
    return copy.deepcopy(
        {
            "app_name": "Moviraq",
            "support_email": "support@example.com",
            "default_language": default or langs[0],
            "languages": [
                {"code": code, "name": LANGUAGE_NAMES[code], "labels": labels()} for code in langs
            ],
            "pages": [page for code in langs for page in pages(code)],
        }
    )


def find(body: dict[str, Any], page: str, lang: str = "en") -> dict[str, Any]:
    return next(p for p in body["pages"] if p["page"] == page and p["lang"] == lang)
