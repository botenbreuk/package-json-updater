"""
Tests for a fetch run that the npm registry rate-limits: the worker stops
sending requests, still serves cached results, marks the rest as not
checked and says why, and the status bar reports how far it got.  Also
what the line above the progress bar says while a run is going.

The registry functions and cache are fakes: nothing touches the network or
the user's own cache and settings files.

Run from the repo root with:

    python -m unittest tests.test_fetch_worker
"""

from __future__ import annotations

import unittest
from app.project_controller import ProjectController
from core.http_client import Cancelled, RateLimitedError
from models.dependency import DependencyInfo
from models.settings import AppSettings
from PyQt6.QtCore import QCoreApplication
from unittest import mock
from workers import fetch_worker
from workers.fetch_worker import FetchWorker, stop_message, wait_message

_app = QCoreApplication.instance() or QCoreApplication([])

_UPDATES = {
    "latest_patch": None,
    "latest_minor": "1.1.0",
    "latest_major": None,
    "patch_age": None,
    "minor_age": 30,
    "major_age": None,
    "current_age": 400,
    "repo_url": None,
}


def _dep(name: str) -> DependencyInfo:
    return DependencyInfo(name, "dependencies", "^1.0.0", "1.0.0")


class _Cache:
    """In-memory stand-in for NpmCache, keyed by name."""

    def __init__(self, entries: dict | None = None) -> None:
        self.entries = dict(entries or {})
        self.flushed = False

    def get(self, name: str, current_version: str, ttl_hours: int) -> dict | None:
        return self.entries.get(name)

    def set(self, name: str, current_version: str, versions: dict) -> None:
        self.entries[name] = versions

    def flush(self) -> None:
        self.flushed = True


class TestRateLimitedRun(unittest.TestCase):
    def run_worker(self, deps: list[DependencyInfo], fetch, cache: _Cache | None = None):
        worker = FetchWorker(deps, 2, cache=cache)
        events: list[tuple] = []
        progress: list[tuple[int, int]] = []
        worker.package_ready.connect(lambda key, updates: events.append(("ready", key[0])))
        worker.error.connect(lambda name, message: events.append(("error", name, message)))
        worker.stopped.connect(lambda reason: events.append(("stopped", reason)))
        worker.finished.connect(lambda: events.append(("finished",)))
        worker.progress.connect(lambda done, total: progress.append((done, total)))
        with (
            mock.patch.object(fetch_worker, "fetch_package_data", fetch),
            mock.patch.object(fetch_worker, "resolve_updates", lambda current, data: _UPDATES),
        ):
            worker.run()
        return events, progress

    def test_stops_asking_but_still_serves_the_cache(self) -> None:
        asked: list[str] = []

        def fetch(name, min_age_days, http):
            asked.append(name)
            if name == "b":
                raise RateLimitedError(429, 300)
            return {}

        cache = _Cache({"c": _UPDATES})
        events, progress = self.run_worker([_dep("a"), _dep("b"), _dep("c"), _dep("d")], fetch, cache)

        reason = "The npm registry is limiting requests from this computer (HTTP 429). Try again in about 5 minutes."
        self.assertEqual(asked, ["a", "b"])
        self.assertEqual(
            events,
            [
                ("ready", "a"),
                ("stopped", reason),
                ("error", "b", f"Not checked: {reason}"),
                ("ready", "c"),
                ("error", "d", f"Not checked: {reason}"),
                ("finished",),
            ],
        )
        self.assertEqual(progress[-1], (4, 4))
        self.assertTrue(cache.flushed)

    def test_cancelling_during_a_back_off_ends_the_run(self) -> None:
        def fetch(name, min_age_days, http):
            if name == "b":
                raise Cancelled()
            return {}

        events, progress = self.run_worker([_dep("a"), _dep("b"), _dep("c")], fetch)
        self.assertEqual(events, [("ready", "a"), ("finished",)])
        self.assertEqual(progress, [(1, 3)])


class TestActivity(unittest.TestCase):
    def test_says_which_package_it_checks(self) -> None:
        worker = FetchWorker([_dep("react"), _dep("cached"), _dep("@scope/pkg")], 2, cache=_Cache({"cached": _UPDATES}))
        said: list[str] = []
        worker.activity.connect(said.append)
        with (
            mock.patch.object(fetch_worker, "fetch_package_data", lambda name, min_age_days, http: {}),
            mock.patch.object(fetch_worker, "resolve_updates", lambda current, data: _UPDATES),
        ):
            worker.run()
        self.assertEqual(said, ["Checking react…", "Checking @scope/pkg…"])  # nothing for the cached one


class TestMessages(unittest.TestCase):
    def test_wait_message(self) -> None:
        self.assertEqual(wait_message(9.2, 429), "The npm registry asked to slow down (HTTP 429) — retrying in 10 s…")
        self.assertEqual(
            wait_message(10, 503), "The npm registry is temporarily unavailable (HTTP 503) — retrying in 10 s…"
        )

    def test_stop_message_says_when_to_try_again(self) -> None:
        self.assertTrue(stop_message(RateLimitedError(429, None)).endswith("Try again later."))
        self.assertTrue(stop_message(RateLimitedError(429, 30)).endswith("Try again in a minute."))
        self.assertTrue(stop_message(RateLimitedError(429, 7200)).endswith("Try again in about 2 hours."))
        self.assertIn("temporarily unavailable (HTTP 503)", stop_message(RateLimitedError(503, None)))


class TestStoppedRunStatus(unittest.TestCase):
    def test_status_bar_says_why_the_run_stopped(self) -> None:
        project = ProjectController(AppSettings(), _Cache())
        checked, skipped = _dep("a"), _dep("b")
        checked.fetch_status, skipped.fetch_status = "done", "error"
        project._deps = [checked, skipped]
        reason = "The npm registry is limiting requests from this computer (HTTP 429). Try again later."
        project._on_fetch_stopped(reason)
        project._on_fetch_finished()
        self.assertEqual(project.statusMessage, f"Stopped after 1 of 2 packages: {reason}")


class TestActivityLine(unittest.TestCase):
    def test_a_back_off_shows_until_the_check_moves_on(self) -> None:
        project = ProjectController(AppSettings(), _Cache())
        project._deps = [_dep("a"), _dep("b")]
        project._on_fetch_activity("Checking a…")
        self.assertEqual((project.fetchActivity, project.fetchWaiting), ("Checking a…", False))

        wait = wait_message(10, 429)
        project._on_fetch_notice(wait)
        self.assertEqual((project.fetchActivity, project.fetchWaiting), (wait, True))
        self.assertEqual(project.statusMessage, wait)

        project._on_progress(1, 2)  # the retry went through
        self.assertEqual((project.fetchActivity, project.fetchWaiting), ("Checking a…", False))
        self.assertEqual((project.fetchCompleted, project.fetchTotal), (1, 2))

        project._on_fetch_notice(wait)
        project._on_fetch_activity("Checking b…")  # the next request is under way
        self.assertEqual((project.fetchActivity, project.fetchWaiting), ("Checking b…", False))

        project._on_fetch_finished()
        self.assertEqual((project.fetchActivity, project.fetchWaiting), ("", False))


if __name__ == "__main__":
    unittest.main()
