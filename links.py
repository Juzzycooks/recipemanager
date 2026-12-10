"""Link helpers.

User-supplied links (recipe sources, calculators) must be http(s): clean_http_url and the
safe_href Jinja filter stop javascript: and other schemes.

Absolute links that leave the app (emails, share links, API responses): when PUBLIC_URL is set, these are built from it and never from the request's
Host header, so a forged Host or X-Forwarded-Host can't redirect them.
"""
import re
from urllib.parse import urlsplit

from flask import current_app, request, url_for


# Browsers drop leading/trailing C0 controls and spaces from a URL and delete tabs and newlines
# anywhere in it, so " JaVaScRiPt:" and "java\tscript:" still run. Normalise the same way first.
_EDGE_JUNK = "".join(chr(c) for c in range(0x21))
_TAB_NEWLINE = re.compile(r"[\t\n\r]")
_UPLOAD_NAME = re.compile(r"^[\w.\-]+$")


def clean_http_url(value):
    """The normalised URL if it is an absolute http(s) link, else "" (also for empty input)."""
    if not isinstance(value, str):
        return ""
    url = _TAB_NEWLINE.sub("", value.strip(_EDGE_JUNK))
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return ""
    return url


def is_http_url(value):
    return bool(clean_http_url(value))


def safe_href(value):
    """Jinja filter: the link if it is http(s), otherwise "#" (blocks javascript:, data: and the like)."""
    return clean_http_url(value) or "#"


def clean_image_ref(value):
    """An image_url we could have produced: an http(s) link or a plain uploads filename; else ""."""
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if _UPLOAD_NAME.match(value):
        return value
    return clean_http_url(value)


def clean_recipe_image(value):
    """A picture a user may give a recipe: an http(s) link or the name of a stored recipe
    picture (recipe_<hex>.jpg); else "". Stricter than clean_image_ref."""
    from images import RECIPE_IMAGE_RE
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if RECIPE_IMAGE_RE.match(value):
        return value
    return clean_http_url(value)[:500]


def parse_public_url(value):
    """'https://recipes.example.com/' -> ('https', 'recipes.example.com', 'https://recipes.example.com').
    Raises ValueError if it isn't an http(s) origin."""
    parts = urlsplit((value or "").strip())
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise ValueError(f"PUBLIC_URL must look like https://recipes.example.com, got {value!r}")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError(f"PUBLIC_URL must be just scheme and host (no path), got {value!r}")
    scheme = parts.scheme.lower()
    return scheme, parts.hostname.lower(), f"{scheme}://{parts.netloc.lower()}"


def site_root():
    """The site's base URL without a trailing slash."""
    base = current_app.config.get("PUBLIC_URL")
    if base:
        return base
    return request.url_root.rstrip("/")


def external_url(endpoint, **values):
    """Like url_for(..., _external=True), but pinned to PUBLIC_URL when it is set."""
    base = current_app.config.get("PUBLIC_URL")
    if base:
        return base + url_for(endpoint, **values)
    return url_for(endpoint, _external=True, **values)
