"""International SEO configuration and locale helpers for rfolio.

Initially publishes verified English ('en') routes and prepares clean locale routing
and reciprocal hreflang scaffolding for Spanish ('es'), Portuguese ('pt'), German ('de'),
French ('fr'), and Hindi ('hi') without publishing unreviewed machine translations.
"""

from __future__ import annotations

from typing import Any

DEFAULT_LOCALE = "en"

LOCALES: dict[str, dict[str, Any]] = {
    "en": {"code": "en", "htmlLang": "en", "name": "English", "published": True, "prefix": ""},
    "es": {"code": "es", "htmlLang": "es", "name": "Español", "published": False, "prefix": "/es"},
    "pt": {"code": "pt", "htmlLang": "pt", "name": "Português", "published": False, "prefix": "/pt"},
    "de": {"code": "de", "htmlLang": "de", "name": "Deutsch", "published": False, "prefix": "/de"},
    "fr": {"code": "fr", "htmlLang": "fr", "name": "Français", "published": False, "prefix": "/fr"},
    "hi": {"code": "hi", "htmlLang": "hi", "name": "हिन्दी", "published": False, "prefix": "/hi"},
}


def get_published_locales() -> list[dict[str, Any]]:
    """Return only locales that have genuinely reviewed and published translations."""
    return [cfg for cfg in LOCALES.values() if cfg.get("published")]


def build_hreflang_links(base_url: str, canonical_path: str) -> str:
    """Generate reciprocal hreflang link tags only for published locales."""
    published = get_published_locales()
    clean_path = "/" if canonical_path == "/" else canonical_path.rstrip("/")
    tags: list[str] = []
    for loc in published:
        prefix = loc["prefix"]
        href = f"{base_url}{prefix}{'' if clean_path == '/' and prefix else clean_path}"
        tags.append(f'<link rel="alternate" hreflang="{loc["htmlLang"]}" href="{href}" />')
    default_href = f"{base_url}{clean_path}"
    tags.append(f'<link rel="alternate" hreflang="x-default" href="{default_href}" />')
    return "\n  ".join(tags)


def get_planned_locales_summary() -> list[dict[str, str]]:
    """Expose locale roadmap metadata for public documentation without auto-publishing."""
    return [
        {
            "code": cfg["code"],
            "name": cfg["name"],
            "status": "Live" if cfg["published"] else "Prepared (awaiting human review)",
            "prefix": cfg["prefix"] or "/",
        }
        for cfg in LOCALES.values()
    ]
