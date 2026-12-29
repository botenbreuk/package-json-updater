"""
The About page's update check: the newest release of this app on GitHub.
No Qt dependency — pure Python.

One request to GitHub's REST API, ``/repos/<owner>/<repo>/releases/latest``,
which answers with the newest release that is neither a draft nor a
pre-release.  Releases rather than tags: the release workflow only creates a
release once all three platform builds have passed, so a pushed tag whose
build failed or is still running is never offered.

Without a token GitHub allows 60 API requests an hour per IP address, shared
by everything on that address.  So: one try, a short timeout and no retries.
Whatever goes wrong (offline, rate limited, an unexpected answer) ends in
``None``, and the About page still links to the releases.
"""

from __future__ import annotations

import requests
from .http_client import USER_AGENT
from dataclasses import dataclass
from packaging.version import InvalidVersion, Version

REPO = "botenbreuk/package-json-updater"
RELEASES_URL = f"https://github.com/{REPO}/releases/latest"  # always opens the newest release
LATEST_RELEASE_API = f"https://api.github.com/repos/{REPO}/releases/latest"
TIMEOUT = 10  # seconds to connect, and again for the answer


@dataclass(frozen=True)
class Release:
    version: str  # "2.5.0": the tag without its "v"
    url: str  # the release's page, with its downloads and notes


def fetch_latest_release(session: requests.Session | None = None) -> Release | None:
    """The newest published release, or None when GitHub doesn't say."""
    get = session.get if session is not None else requests.get
    try:
        resp = get(
            LATEST_RELEASE_API,
            headers={"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT},
            timeout=TIMEOUT,
        )
        if resp.status_code != 200:  # 403 / 429: rate limited; 404: no release yet
            return None
        data = resp.json()
    except (requests.RequestException, ValueError):
        return None
    tag = data.get("tag_name") if isinstance(data, dict) else None
    if not isinstance(tag, str):
        return None
    version = tag.removeprefix("v")
    try:
        Version(version)
    except InvalidVersion:
        return None
    url = data.get("html_url")
    if not isinstance(url, str) or not url.startswith("https://github.com/"):
        url = RELEASES_URL  # the page is opened in the browser: only ever a GitHub one
    return Release(version, url)


def is_newer(latest: str, current: str) -> bool:
    """
    Whether release *latest* is newer than this build's *current* version.
    PEP 440 order, so a development build (``2.5.1.dev0``) is newer than the
    release before it (``2.5.0``) and older than its own (``2.5.1``).  An
    unreadable version is never newer.
    """
    try:
        return Version(latest) > Version(current)
    except InvalidVersion:
        return False
