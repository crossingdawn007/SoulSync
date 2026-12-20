"""Cloudflare clearance for lucida.to, minted by FlareSolverr.

lucida.to sits behind a Cloudflare challenge that a plain HTTP client cannot
pass. The ``lucida`` downloader and lucidadl's in-process client both read one
cookie from ``LUCIDADL_HOME/clearance.json`` (``{"cf_clearance": ..., "ua":
...}``), so this module owns getting that cookie and writing it where they
expect it. No browser runs in this pod: FlareSolverr solves the challenge.

A cookie older than ``MAX_COOKIE_AGE_SECONDS`` is treated as absent: it is
short-lived, and a stale cookie costs a full round trip before the 403 forces
a refresh anyway.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

#: The target whose clearance is needed. A mint that loads a different URL
#: would produce a cookie scoped to the wrong site: a silent 403 loop.
CLEARANCE_TARGET = "https://lucida.to/"

#: cf_clearance lives about 30 minutes. Older means "mint again".
MAX_COOKIE_AGE_SECONDS = 1800

#: Reuse one FlareSolverr browser session so a warm solve stays warm.
DEFAULT_SESSION = "soulsync"


def clearance_path(home) -> Path:
    """Where lucidadl reads (and this module writes) the cookie."""
    return Path(home) / "clearance.json"


def has_clearance(home) -> bool:
    """True when a young enough cookie with a user-agent is on disk."""
    path = clearance_path(home)
    try:
        if time.time() - path.stat().st_mtime > MAX_COOKIE_AGE_SECONDS:
            return False
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return bool(payload.get("ua"))


def ensure_clearance(home, flaresolverr_url, session: str = DEFAULT_SESSION) -> bool:
    """Make ``clearance.json`` usable, minting it through FlareSolverr.

    Returns True when a cookie is (already or now) on disk, False when no
    FlareSolverr is configured or the solve failed. Callers degrade to "no
    remote results" / a retryable error; they never launch a browser.
    """
    if has_clearance(home):
        return True
    if not flaresolverr_url:
        return False

    import httpx

    url = flaresolverr_url.rstrip("/") + "/v1"
    # Headroom over maxTimeout: a cold solve measures 60-105s.
    with httpx.Client(timeout=150) as client:
        try:
            # An existing session is not an error: the browser is warm,
            # which is the state we wanted anyway.
            client.post(url, json={"cmd": "sessions.create", "session": session})
            r = client.post(
                url,
                json={
                    "cmd": "request.get",
                    "url": CLEARANCE_TARGET,
                    "session": session,
                    "maxTimeout": 120000,
                },
            )
        except httpx.HTTPError:
            return False

    try:
        solution = (r.json() or {}).get("solution") or {}
    except ValueError:
        return False

    ua = solution.get("userAgent") or ""
    cf_clearance = next(
        (
            cookie.get("value")
            for cookie in (solution.get("cookies") or [])
            if cookie.get("name") == "cf_clearance"
        ),
        None,
    )
    if not ua or not cf_clearance:
        return False

    path = clearance_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"cf_clearance": cf_clearance, "ua": ua}, ensure_ascii=False),
        encoding="utf-8",
    )
    return True
