"""
Tests for a check that is cancelled while it runs, because a new one starts
(Refresh or ⌘R, a git pull, a changed setting) or the file is closed.  The
cancelled check still delivers the signals it had queued; they must not end
or alter the check that replaced it.  And a check that runs to the end
still delivers every result, on the main thread.

The workers are fakes, or the real one with a fake registry: nothing touches
the network or the user's own cache and settings files.

Run from the repo root with:

    python -m unittest tests.test_fetch_restart
"""

from __future__ import annotations

import threading
import time
import unittest
from app import project_controller
from app.project_controller import ProjectController
from models.dependency import DependencyInfo
from models.settings import AppSettings
from PyQt6.QtCore import QCoreApplication, QObject, pyqtSignal
from unittest import mock
from workers import fetch_worker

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
    """Stand-in for NpmCache that never has anything cached."""

    def get(self, name: str, current_version: str, ttl_hours: int) -> dict | None:
        return None

    def set(self, name: str, current_version: str, versions: dict) -> None:
        pass

    def flush(self) -> None:
        pass

    def invalidate(self, name: str, current_version: str) -> None:
        pass


class _Worker(QObject):
    """Stand-in for FetchWorker with the same signals, which sends only what a test emits."""

    package_ready = pyqtSignal(object, dict)
    progress = pyqtSignal(int, int)
    error = pyqtSignal(str, str)
    activity = pyqtSignal(str)
    notice = pyqtSignal(str)
    stopped = pyqtSignal(str)
    finished = pyqtSignal()

    def cancel(self) -> None:
        pass

    def run(self) -> None:
        pass  # its thread stays up, idle, until it is told to quit


def _project_with(deps: list[DependencyInfo]) -> ProjectController:
    project = ProjectController(AppSettings(), _Cache())
    project._deps = deps
    project._by_rowkey = {d.row_key: d for d in deps}
    project._model.set_deps(deps)
    return project


def _wait_until(done, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not done():
        if time.monotonic() > deadline:
            raise AssertionError("timed out")
        _app.processEvents()
        time.sleep(0.005)


class TestCancelledCheck(unittest.TestCase):
    def setUp(self) -> None:
        self.workers: list[_Worker] = []
        patcher = mock.patch.object(project_controller, "FetchWorker", self._new_worker)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.project = _project_with([_dep("a"), _dep("b")])
        self.addCleanup(self.project.shutdown)

    def _new_worker(self, *args, **kwargs) -> _Worker:
        self.workers.append(_Worker())
        return self.workers[-1]

    def _finish(self, worker: _Worker) -> None:
        """Let *worker*'s check end the way a real one does: its thread quits and says so."""
        thread = self.project._thread
        worker.finished.emit()
        thread.wait()
        _app.processEvents()

    def test_a_restart_leaves_the_new_check_running(self) -> None:
        project = self.project
        project.startFetch()
        cancelled = self.workers[-1]
        project.startFetch()  # a Refresh while the first check still runs
        current = self.workers[-1]

        # What the cancelled check still sends arrives after the new one started,
        # and so does its thread's finished signal.
        cancelled.progress.emit(2, 2)
        cancelled.activity.emit("Checking b…")
        cancelled.stopped.emit("The npm registry is limiting requests from this computer (HTTP 429).")
        _app.processEvents()

        self.assertTrue(project.isFetching)
        self.assertEqual((project.fetchCompleted, project.fetchTotal), (0, 2))
        self.assertEqual(project.fetchActivity, "Starting…")
        self.assertEqual(project.statusMessage, "Fetching updates for 2 packages…")

        current.progress.emit(1, 2)
        self.assertEqual(project.fetchCompleted, 1)
        self._finish(current)
        self.assertFalse(project.isFetching)
        # Not "Stopped after…": the rate limit hit the cancelled check, not this one.
        self.assertTrue(project.statusMessage.startswith("Done — 2 packages checked."))

    def test_closing_the_file_ends_the_check(self) -> None:
        self.project.startFetch()
        self.project.closeFile()
        _app.processEvents()
        self.assertFalse(self.project.isFetching)
        self.assertEqual((self.project.statusMessage, self.project.fetchActivity), ("", ""))

    def test_a_restart_with_nothing_left_to_check_ends_the_check(self) -> None:
        self.project.startFetch()
        self.project._deps = []  # every dependency was removed from the file meanwhile
        self.project.startFetch()
        _app.processEvents()
        self.assertFalse(self.project.isFetching)
        self.assertEqual((self.project.statusMessage, self.project.fetchActivity), ("", ""))


class TestUninterruptedCheck(unittest.TestCase):
    def test_every_result_arrives_on_the_main_thread(self) -> None:
        handled_on: set[int] = set()
        on_package_ready = ProjectController._on_package_ready

        def recording(project, row_key, updates) -> None:
            handled_on.add(threading.get_ident())
            on_package_ready(project, row_key, updates)

        deps = [_dep(name) for name in "abcdefgh"]
        with (
            mock.patch.object(ProjectController, "_on_package_ready", recording),
            mock.patch.object(fetch_worker, "fetch_package_data", lambda name, min_age_days, http: {}),
            mock.patch.object(fetch_worker, "resolve_updates", lambda current, data: _UPDATES),
        ):
            project = _project_with(deps)
            self.addCleanup(project.shutdown)
            project.startFetch()
            _wait_until(lambda: not project.isFetching)

        self.assertEqual(handled_on, {threading.get_ident()})
        self.assertEqual([d.fetch_status for d in deps], ["done"] * 8)
        self.assertEqual((project.fetchCompleted, project.fetchTotal), (8, 8))
        self.assertTrue(project.statusMessage.startswith("Done — 8 packages checked."))


if __name__ == "__main__":
    unittest.main()
