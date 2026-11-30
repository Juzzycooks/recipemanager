"""Absolute links that leave the app (emails, share links, API responses).

When PUBLIC_URL is set, these are built from it and never from the request's
Host header, so a forged Host or X-Forwarded-Host can't redirect them.
"""
from urllib.parse import urlsplit

from flask import current_app, request, url_for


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
