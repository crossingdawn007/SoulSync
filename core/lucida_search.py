"""In-process lucida search through the vendored lucidadl client.

lucidadl's ``lucida search`` subcommand is an interactive picker with no
machine-readable flag, so scraping its table is not an option. Instead this
module calls the same client the CLI calls (``LucidaClient.search``) and
returns plain dicts for the download plugin.

Clearance comes from :mod:`core.lucida_clearance` (FlareSolverr); no browser
runs here.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from core.lucida_clearance import ensure_clearance


def _external_id(url: str) -> str:
    """A stable id from a lucida result URL.

    lucida result URLs are service URLs (``https://open.qobuz.com/album/xyz``),
    so the URL itself is the identifier; the trailing path segment is used for
    readability in paths and logs.
    """
    tail = url.rstrip("/").rsplit("/", 1)[-1]
    return tail or url


def _duration(item: dict[str, Any]) -> int | None:
    for key in ("duration", "duration_s", "durationSeconds"):
        value = item.get(key)
        if isinstance(value, (int, float)) and value > 0:
            return int(value)
        if isinstance(value, str) and value.isdigit():
            return int(value)
    return None


async def search(
    query: str,
    limit: int,
    service: str,
    home,
    flaresolverr_url: str,
    strict: bool = False,
) -> list[dict[str, Any]]:
    """Search lucida and return ``album``/``track`` hit dicts, capped at ``limit``.

    An empty primary result is not a failure: a catalogue may simply not hold
    the release (qobuz's country matters, for instance), so unless ``strict``
    each fallback service is tried until one yields results - exactly what the
    vendored CLI does.
    """
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    # lucidadl reads the state dir (clearance + dedup state) from the env.
    os.environ["LUCIDADL_HOME"] = str(home)

    if not ensure_clearance(home, flaresolverr_url):
        return []

    from lucidadl.api import FALLBACK_SERVICES, LucidaClient, default_country
    from lucidadl.session import acquire_clearance, load_clearance

    cf, ua = load_clearance()

    async def _acquire():
        return await acquire_clearance(hidden=True)

    client = LucidaClient(
        cf,
        ua,
        acquire=_acquire,
        country=default_country(service),
        log=lambda *_: None,
    )
    await client.start_http()
    try:
        result = await client.search(query, service)
        if not strict and not (result.get("tracks") or result.get("albums")):
            for fallback in FALLBACK_SERVICES:
                if fallback == service:
                    continue
                client.country = default_country(fallback)
                try:
                    candidate = await client.search(query, fallback)
                except Exception:  # noqa: BLE001 - a fallback miss is not an error
                    continue
                if candidate.get("tracks") or candidate.get("albums"):
                    result = candidate
                    break
                client.country = default_country(service)
    finally:
        await client.aclose()

    out: list[dict[str, Any]] = []
    for kind in ("album", "track"):
        for item in (result.get(kind + "s") or [])[:limit]:
            url = item.get("url")
            if not url:
                continue
            out.append(
                {
                    "service": "lucida",
                    "kind": kind,
                    "external_id": _external_id(url),
                    "url": url,
                    "title": item.get("title") or "",
                    "artist": item.get("artist") or "",
                    "album": item.get("album") or "",
                    "duration_s": _duration(item),
                }
            )
    return out[:limit]
