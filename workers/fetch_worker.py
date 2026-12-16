"""
Background QThread worker that fetches npm registry data for a list of packages.
Emits signals as each package result arrives so the UI can update incrementally.

Cache behaviour
---------------
Pass an ``NpmCache`` instance and a ``cache_ttl_hours`` value to enable
caching.  Set ``bypass_cache=True`` (Refresh button) to force fresh fetches
for all packages regardless of cached data.  Cache is flushed to disk after
the last package is processed.

Rate limiting
-------------
All requests of a run go through one ``HttpClient``, which paces them and
waits out short 429 / 503 back-offs (``notice`` says so meanwhile).  When
the registry keeps refusing, the worker sends no more requests: cached
results are still served, every other package gets a "Not checked" error,
and ``stopped`` carries the reason.

Activity
--------
Before each live lookup, ``activity`` says which package is being checked,
so the UI can show more than a bare progress bar.  Cached results are
instant and emit no activity.
"""

from __future__ import annotations

import math
from core.http_client import Cancelled, HttpClient, RateLimitedError
from core.npm_cache import NpmCache
from core.npm_registry import NpmFetchError, fetch_package_data, resolve_updates
from models.dependency import DependencyInfo
from PyQt6.QtCore import QObject, pyqtSignal


class FetchWorker(QObject):
    """
    Move an instance of this to a QThread, then call run() via the thread's
    started signal.

    Signals
    -------
    package_ready(name, updates_dict)
        Emitted after a successful fetch or cache hit.
    progress(completed, total)
        Emitted after each package (success, cache hit, or error).
    error(name, message)
        Emitted when a fetch fails, or is skipped after ``stopped``.
    activity(message)
        Emitted before a package is looked up on the registry, e.g.
        "Checking react…".
    notice(message)
        Emitted while waiting out a back-off that the registry asked for.
    stopped(reason)
        Emitted once when the registry keeps refusing requests; the rest of
        the run only serves cached results.
    finished()
        Emitted when all packages are processed (or after cancel).
    """

    package_ready = pyqtSignal(object, dict)
    progress = pyqtSignal(int, int)
    error = pyqtSignal(str, str)
    activity = pyqtSignal(str)
    notice = pyqtSignal(str)
    stopped = pyqtSignal(str)
    finished = pyqtSignal()

    def __init__(
        self,
        packages: list[DependencyInfo],
        min_age_days: int,
        cache: NpmCache | None = None,
        cache_ttl_hours: int = 24,
        bypass_cache: bool = False,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._packages = packages
        self._min_age_days = min_age_days
        self._cache = cache
        self._cache_ttl_hours = cache_ttl_hours
        self._bypass_cache = bypass_cache
        self._cancelled = False
        self._stop_reason: str | None = None

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        total = len(self._packages)
        with HttpClient(should_stop=lambda: self._cancelled, on_wait=self._report_wait) as http:
            for i, dep in enumerate(self._packages):
                if self._cancelled:
                    break

                cached = self._cached(dep)
                if cached is not None:
                    self.package_ready.emit(dep.row_key, cached)
                elif self._stop_reason is not None:
                    self.error.emit(dep.name, f"Not checked: {self._stop_reason}")
                else:
                    try:
                        self._fetch(dep, http)
                    except Cancelled:
                        break

                self.progress.emit(i + 1, total)

        if self._cache:
            self._cache.flush()

        self.finished.emit()

    def _cached(self, dep: DependencyInfo) -> dict | None:
        if self._bypass_cache or not self._cache:
            return None
        cached = self._cache.get(dep.name, dep.current_version, self._cache_ttl_hours)
        if cached is not None and "current_age" not in cached:
            return None  # stale entry — re-fetch to populate current_age
        return cached

    def _fetch(self, dep: DependencyInfo, http: HttpClient) -> None:
        """Fetch one package live and report the outcome; Cancelled propagates."""
        self.activity.emit(f"Checking {dep.name}…")
        try:
            registry_data = fetch_package_data(dep.name, self._min_age_days, http)
            updates = resolve_updates(dep.current_version, registry_data)
        except Cancelled:
            raise
        except RateLimitedError as exc:
            self._stop_reason = stop_message(exc)
            self.stopped.emit(self._stop_reason)
            self.error.emit(dep.name, f"Not checked: {self._stop_reason}")
            return
        except NpmFetchError as exc:
            self.error.emit(dep.name, str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            self.error.emit(dep.name, f"Unexpected error: {exc}")
            return

        if self._cache:
            self._cache.set(dep.name, dep.current_version, updates)
        self.package_ready.emit(dep.row_key, updates)

    def _report_wait(self, seconds: float, status_code: int) -> None:
        self.notice.emit(wait_message(seconds, status_code))


def wait_message(seconds: float, status_code: int) -> str:
    """Status text while waiting out a back-off."""
    what = (
        "The npm registry asked to slow down" if status_code == 429 else "The npm registry is temporarily unavailable"
    )
    return f"{what} (HTTP {status_code}) — retrying in {math.ceil(seconds)} s…"


def stop_message(exc: RateLimitedError) -> str:
    """Why the run stopped, and when to try again."""
    if exc.status_code == 429:
        what = "The npm registry is limiting requests from this computer"
    else:
        what = "The npm registry is temporarily unavailable"
    return f"{what} (HTTP {exc.status_code}). Try again {_retry_hint(exc.retry_after)}."


def _retry_hint(seconds: float | None) -> str:
    if not seconds:
        return "later"
    minutes = math.ceil(seconds / 60)
    if minutes <= 1:
        return "in a minute"
    if minutes < 90:
        return f"in about {minutes} minutes"
    return f"in about {round(minutes / 60)} hours"
