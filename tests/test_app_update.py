"""
Tests for the About page's update check: reading GitHub's answer about the
newest release, comparing it with this build's version, and the state the
AppController keeps for the page (GitHub asked once a session, again only
after a failed check, nothing reported after shutdown).

No network: a fake session answers for GitHub, and the controller tests
replace fetch_latest_release.

Run from the repo root with:

    python -m unittest tests.test_app_update
"""

from __future__ import annotations

import os
import requests
import tempfile
import threading
import time
import unittest
from app.app_controller import AppController
from collections.abc import Callable
from core import app_update
from core.app_update import Release, fetch_latest_release, is_newer
from core.http_client import USER_AGENT
from core.npm_cache import NpmCache
from models.settings import AppSettings
from PyQt6.QtCore import QCoreApplication
from unittest import mock

_app = QCoreApplication.instance() or QCoreApplication([])

_PAGE = "https://github.com/botenbreuk/package-json-updater/releases/tag/v2.6.0"


class _Response:
    def __init__(self, status_code: int, payload: object = None) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> object:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _Session:
    """Answers every request with *answer*, raising it when it is an exception; records the calls."""

    def __init__(self, answer: _Response | Exception) -> None:
        self._answer = answer
        self.calls: list[tuple[str, dict]] = []

    def get(self, url: str, **kwargs) -> _Response:
        self.calls.append((url, kwargs))
        if isinstance(self._answer, Exception):
            raise self._answer
        return self._answer


def _latest(answer: _Response | Exception) -> Release | None:
    return fetch_latest_release(_Session(answer))


class FetchLatestReleaseTest(unittest.TestCase):
    def test_reads_the_version_and_page_of_the_latest_release(self) -> None:
        release = _latest(_Response(200, {"tag_name": "v2.6.0", "html_url": _PAGE}))
        self.assertEqual(release, Release("2.6.0", _PAGE))

    def test_asks_the_releases_api_once_naming_the_app(self) -> None:
        session = _Session(_Response(200, {"tag_name": "v2.6.0", "html_url": _PAGE}))
        fetch_latest_release(session)
        self.assertEqual(len(session.calls), 1)
        url, kwargs = session.calls[0]
        self.assertEqual(url, "https://api.github.com/repos/botenbreuk/package-json-updater/releases/latest")
        self.assertEqual(kwargs["headers"]["User-Agent"], USER_AGENT)
        self.assertEqual(kwargs["timeout"], app_update.TIMEOUT)

    def test_rate_limited_or_no_release_gives_none(self) -> None:
        for status in (403, 429, 404, 500):
            with self.subTest(status=status):
                self.assertIsNone(_latest(_Response(status, {"message": "API rate limit exceeded"})))

    def test_network_failure_gives_none(self) -> None:
        for error in (requests.ConnectionError("offline"), requests.Timeout("too slow")):
            with self.subTest(error=type(error).__name__):
                self.assertIsNone(_latest(error))

    def test_unexpected_answer_gives_none(self) -> None:
        not_json = requests.JSONDecodeError("Expecting value", "<html>", 0)
        for payload in (not_json, ValueError("not JSON"), [], {}, {"tag_name": None}, {"tag_name": "nightly"}):
            with self.subTest(payload=payload):
                self.assertIsNone(_latest(_Response(200, payload)))

    def test_a_page_outside_github_becomes_the_releases_link(self) -> None:
        for page in (None, "javascript:alert(1)", "https://example.com/v2.6.0", "https://github.com.example.com/"):
            with self.subTest(page=page):
                release = _latest(_Response(200, {"tag_name": "v2.6.0", "html_url": page}))
                self.assertEqual(release, Release("2.6.0", app_update.RELEASES_URL))

    def test_releases_link_opens_the_newest_release(self) -> None:
        self.assertEqual(app_update.RELEASES_URL, "https://github.com/botenbreuk/package-json-updater/releases/latest")


class IsNewerTest(unittest.TestCase):
    def test_a_later_release_is_newer(self) -> None:
        for latest, current in (("2.6.0", "2.5.0"), ("2.5.1", "2.5.0"), ("3.0.0", "2.9.9"), ("2.10.0", "2.9.0")):
            with self.subTest(latest=latest, current=current):
                self.assertTrue(is_newer(latest, current))

    def test_the_same_or_an_earlier_release_is_not(self) -> None:
        for latest, current in (("2.5.0", "2.5.0"), ("2.4.0", "2.5.0"), ("2.9.0", "2.10.0")):
            with self.subTest(latest=latest, current=current):
                self.assertFalse(is_newer(latest, current))

    def test_a_dev_build_sits_between_the_release_before_and_its_own(self) -> None:
        self.assertFalse(is_newer("2.5.0", "2.5.1.dev0"))
        self.assertTrue(is_newer("2.5.1", "2.5.1.dev0"))

    def test_an_unreadable_version_is_never_newer(self) -> None:
        self.assertFalse(is_newer("nightly", "2.5.0"))
        self.assertFalse(is_newer("2.6.0", "my-build"))


def _shut_down(appc: AppController) -> None:
    """
    Stop *appc*'s background work, then deliver what it queued while *appc*
    is still alive.  Left queued, it would reach *appc* after the garbage
    collector has taken it apart, crashing whichever later test runs the
    event loop.
    """
    appc.shutdown()
    QCoreApplication.sendPostedEvents()


def _process_events_until(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    """Run the event loop until *condition* holds: the check's answer arrives as a queued signal."""
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("timed out waiting for the update check")
        QCoreApplication.processEvents()
        time.sleep(0.005)


def _update_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "update-check"]


class AppControllerUpdateCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        cfg = tempfile.TemporaryDirectory()
        self.addCleanup(cfg.cleanup)
        env_vars = ("XDG_CONFIG_HOME", "APPDATA", "XDG_CACHE_HOME")
        backup = {v: os.environ.get(v) for v in env_vars}
        for v in env_vars:
            os.environ[v] = cfg.name

        def restore() -> None:
            for v, val in backup.items():
                if val is None:
                    os.environ.pop(v, None)
                else:
                    os.environ[v] = val

        self.addCleanup(restore)

        self.settings = AppSettings()
        self.settings.load()
        self.appc = AppController(self.settings, NpmCache())
        self.addCleanup(_shut_down, self.appc)

    def _check(self, answer: Release | None, version: str = "2.5.0") -> mock.Mock:
        """One call as the About page makes it, GitHub answering *answer*, this build being *version*."""
        with (
            mock.patch("app.app_controller.fetch_latest_release", return_value=answer) as fetch,
            mock.patch("app.app_controller.VERSION", version),
        ):
            self.appc.checkForAppUpdate()
            _process_events_until(lambda: self.appc.updateState != "checking")
        return fetch

    def test_starts_without_asking(self) -> None:
        self.assertEqual(self.appc.updateState, "idle")
        self.assertEqual(self.appc.releasesUrl, app_update.RELEASES_URL)

    def test_a_newer_release_is_offered(self) -> None:
        self._check(Release("2.6.0", _PAGE), version="2.5.0")
        self.assertEqual(self.appc.updateState, "available")
        self.assertEqual(self.appc.latestVersion, "2.6.0")
        self.assertEqual(self.appc.latestReleaseUrl, _PAGE)

    def test_the_same_release_is_up_to_date(self) -> None:
        self._check(Release("2.5.0", _PAGE), version="2.5.0")
        self.assertEqual(self.appc.updateState, "current")

    def test_a_dev_build_is_not_offered_the_release_before_it(self) -> None:
        self._check(Release("2.5.0", _PAGE), version="2.5.1.dev0")
        self.assertEqual(self.appc.updateState, "current")

    def test_shows_checking_until_github_answers(self) -> None:
        states: list[str] = []
        self.appc.updateCheckChanged.connect(lambda: states.append(self.appc.updateState))
        self._check(Release("2.6.0", _PAGE), version="2.5.0")
        self.assertEqual(states, ["checking", "available"])

    def test_github_is_asked_once_a_session(self) -> None:
        self._check(Release("2.5.0", _PAGE), version="2.5.0")
        fetch = self._check(Release("2.6.0", _PAGE), version="2.5.0")
        fetch.assert_not_called()
        self.assertEqual(self.appc.updateState, "current")

    def test_a_failed_check_is_tried_again(self) -> None:
        self._check(None)
        self.assertEqual(self.appc.updateState, "failed")
        self.assertEqual(self.appc.latestVersion, "")
        fetch = self._check(Release("2.6.0", _PAGE), version="2.5.0")
        fetch.assert_called_once()
        self.assertEqual(self.appc.updateState, "available")

    def test_no_second_request_while_one_runs(self) -> None:
        github_answers = threading.Event()

        def slow_fetch() -> Release:
            github_answers.wait(5)
            return Release("2.6.0", _PAGE)

        with (
            mock.patch("app.app_controller.fetch_latest_release", side_effect=slow_fetch) as fetch,
            mock.patch("app.app_controller.VERSION", "2.5.0"),
        ):
            self.appc.checkForAppUpdate()
            self.appc.checkForAppUpdate()
            github_answers.set()
            _process_events_until(lambda: self.appc.updateState != "checking")
        self.assertEqual(fetch.call_count, 1)

    def test_shutdown_leaves_a_running_check_behind_unheard(self) -> None:
        github_answers = threading.Event()

        def slow_fetch() -> Release:
            github_answers.wait(5)
            return Release("2.6.0", _PAGE)

        with mock.patch("app.app_controller.fetch_latest_release", side_effect=slow_fetch):
            self.appc.checkForAppUpdate()
            self.appc.shutdown()
            # shutdown() didn't wait for GitHub, and the thread won't hold up the exit.
            running = _update_threads()
            self.assertEqual(len(running), 1)
            self.assertTrue(running[0].daemon)
            github_answers.set()
            running[0].join(5)
        QCoreApplication.processEvents()
        self.assertEqual(self.appc.updateState, "checking")


if __name__ == "__main__":
    unittest.main(verbosity=2)
