"""
HTTP access for the npm registry client, built to go easy on the server.
No Qt dependency — pure Python.

* Each client keeps one ``requests.Session``, so a fetch run reuses its
  connections instead of opening a new TLS connection per request, and
  sends a User-Agent that names this app.
* Request starts are spaced at least ``MIN_INTERVAL`` seconds apart across
  the whole process, so a big project is checked at a steady pace rather
  than in a burst.
* On 429 Too Many Requests or 503 Service Unavailable the client waits as
  long as the server asks (``Retry-After``) and tries again, at most
  ``MAX_RETRIES`` times.  When the server asks for longer than
  ``MAX_RETRY_WAIT``, or keeps refusing, it raises ``RateLimitedError`` so
  the caller stops instead of sending more requests.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Callable, Optional

import requests

from _version import VERSION

USER_AGENT = (f"package-json-updater/{VERSION} "
              "(+https://github.com/botenbreuk/package-json-updater)")
TIMEOUT = 15             # seconds per request
MIN_INTERVAL = 0.2       # seconds between request starts: at most 5 per second
MAX_RETRIES = 2          # retries after a 429 / 503 before giving up
DEFAULT_RETRY_WAIT = 10  # seconds without a Retry-After; doubles on the second retry
MAX_RETRY_WAIT = 60      # seconds; a longer Retry-After stops the run instead

_RETRY_STATUSES = (429, 503)

_pace_lock = threading.Lock()
_last_start = float("-inf")  # time.monotonic() when the latest request was sent


class RateLimitedError(Exception):
    """The server keeps answering 429 / 503: stop sending requests."""

    def __init__(self, status_code: int, retry_after: Optional[float]) -> None:
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code
        self.retry_after = retry_after  # seconds the server asked for, if it said


class Cancelled(Exception):
    """The caller asked to stop while the client was waiting."""


class HttpClient:
    """
    *should_stop* is polled while waiting, so a cancelled fetch stops within
    a fraction of a second.  *on_wait(seconds, status_code)* is called before
    each back-off, e.g. to tell the user why nothing is happening.
    """

    def __init__(
        self,
        should_stop: Callable[[], bool] = lambda: False,
        on_wait: Optional[Callable[[float, int], None]] = None,
        session: Optional[requests.Session] = None,
    ) -> None:
        self._should_stop = should_stop
        self._on_wait = on_wait
        self._session = session if session is not None else requests.Session()
        self._session.headers["User-Agent"] = USER_AGENT

    def __enter__(self) -> HttpClient:
        return self

    def __exit__(self, *_) -> None:
        self.close()

    def close(self) -> None:
        self._session.close()

    def get(self, url: str, **kwargs) -> requests.Response:
        return self.request("GET", url, **kwargs)

    def request(self, method: str, url: str, **kwargs) -> requests.Response:
        """
        Send one request and return the response, whatever its status, once
        it is not a 429 / 503.  Network failures raise
        ``requests.RequestException`` as usual.
        """
        kwargs.setdefault("timeout", TIMEOUT)
        retries = 0
        while True:
            self._wait_for_turn()
            resp = self._session.request(method, url, **kwargs)
            if resp.status_code not in _RETRY_STATUSES:
                return resp
            asked = retry_after_seconds(resp.headers.get("Retry-After"))
            if retries >= MAX_RETRIES or (asked is not None and asked > MAX_RETRY_WAIT):
                raise RateLimitedError(resp.status_code, asked)
            retries += 1
            wait = asked if asked is not None else DEFAULT_RETRY_WAIT * retries
            if self._on_wait is not None:
                self._on_wait(wait, resp.status_code)
            self._sleep(wait)

    def _wait_for_turn(self) -> None:
        """Wait until MIN_INTERVAL has passed since the latest request, then take the turn."""
        global _last_start
        with _pace_lock:
            self._sleep(_last_start + MIN_INTERVAL - time.monotonic())
            _last_start = time.monotonic()

    def _sleep(self, seconds: float) -> None:
        """Sleep in short steps; raise Cancelled as soon as the caller wants to stop."""
        deadline = time.monotonic() + seconds
        while True:
            if self._should_stop():
                raise Cancelled()
            left = deadline - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, 0.1))


def parse_http_date(value: Optional[str]) -> Optional[datetime]:
    """An HTTP date header (e.g. Last-Modified) as a UTC datetime; None if absent or invalid."""
    if not value:
        return None
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone.utc)


def retry_after_seconds(value: Optional[str]) -> Optional[float]:
    """A Retry-After header (delay-seconds or an HTTP date) in seconds; None if absent or invalid."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    when = parse_http_date(value)
    if when is None:
        return None
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
