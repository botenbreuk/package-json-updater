"""
Controller for the currently-open project: opening / closing a package.json,
the recent-files list, the dependency table model, live registry fetches, and
single-row updates.  Exposed to QML as the ``Project`` context property.
"""

from __future__ import annotations

import os
from .dependency_model import DependencyFilterProxy, DependencyModel, row_id
from .recent_files_model import RecentFilesModel
from collections.abc import Callable
from core.npm_cache import NpmCache
from core.package_json import load as load_package
from core.package_json import save as save_package
from core.package_manager import PackageManager
from core.semver_utils import apply_prefix
from functools import partial
from models.dependency import DependencyInfo
from models.settings import AppSettings
from PyQt6.QtCore import (
    QObject,
    QThread,
    QUrl,
    pyqtProperty,
    pyqtSignal,
    pyqtSlot,
)
from workers.fetch_worker import FetchWorker


class ProjectController(QObject):
    hasFileChanged = pyqtSignal()
    projectChanged = pyqtSignal()
    recentsChanged = pyqtSignal()
    openError = pyqtSignal(str, str)  # title, body
    fetchingChanged = pyqtSignal()
    statusChanged = pyqtSignal()
    countChanged = pyqtSignal()
    selectionChanged = pyqtSignal()
    progressChanged = pyqtSignal()
    activityChanged = pyqtSignal()
    longestVersionsChanged = pyqtSignal()
    infoMessage = pyqtSignal(str, str)  # title, body
    confirmUpdateAll = pyqtSignal(int, str, str)  # count, mode label, mode key

    def __init__(self, settings: AppSettings, cache: NpmCache | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._cache = cache if cache is not None else NpmCache()
        self._recent_model = RecentFilesModel(self)

        self._model = DependencyModel(self)
        self._proxy = DependencyFilterProxy(self)
        self._proxy.setSourceModel(self._model)
        self._proxy.set_hide_uptodate(settings.hide_uptodate)
        self._proxy.set_old_threshold(settings.old_version_threshold_days)

        self._file_path: str = ""
        self._original_data: dict = {}
        self._deps: list[DependencyInfo] = []
        self._active_pm = settings.active_package_manager("")  # kept in sync via setActivePackageManager
        self._by_rowkey: dict[tuple, DependencyInfo] = {}
        self._pending_install_names: set[str] = set()

        self._thread: QThread | None = None
        self._worker: FetchWorker | None = None
        self._check = 0  # number of the current check (see _from_run)
        self._zombie_threads: list = []
        self._is_fetching = False
        self._fetch_completed = 0
        self._fetch_total = 0
        self._fetch_activity = ""  # what the running fetch is doing, shown above the progress bar
        self._fetch_notice = ""  # the back-off it is waiting out, or ""
        self._stop_reason = ""  # why the last fetch stopped early (rate limited), or ""
        self._status = ""
        self._count_summary = ""
        self._selected_count = 0
        self._selectable_count = 0
        self._header_checked = False
        self._longest_versions = self._model.longest_versions()
        self._longest_versions_path = ""
        self._model.modelReset.connect(self._recompute_longest_versions)
        self._model.dataChanged.connect(self._recompute_longest_versions)

        self._refresh_recents()

    # ── exposed models ───────────────────────────────────────────────────────

    @pyqtProperty(QObject, constant=True)
    def dependencies(self) -> DependencyFilterProxy:
        return self._proxy

    @pyqtProperty(QObject, constant=True)
    def recentFiles(self) -> RecentFilesModel:
        return self._recent_model

    # ── current project ────────────────────────────────────────────────────────

    @pyqtProperty(bool, notify=hasFileChanged)
    def hasFile(self) -> bool:
        return bool(self._file_path)

    @pyqtProperty(str, notify=projectChanged)
    def filePath(self) -> str:
        return self._file_path

    @pyqtProperty(str, notify=projectChanged)
    def projectName(self) -> str:
        return os.path.basename(os.path.dirname(self._file_path)) if self._file_path else ""

    @pyqtProperty(int, notify=projectChanged)
    def depCount(self) -> int:
        return len(self._deps)

    @pyqtProperty(str, notify=projectChanged)
    def projectDir(self) -> str:
        return os.path.dirname(self._file_path) if self._file_path else ""

    @pyqtProperty(bool, notify=fetchingChanged)
    def canUpdateAll(self) -> bool:
        return not self._is_fetching and bool(self._deps)

    # ── status / counts / fetch state ────────────────────────────────────────

    @pyqtProperty(bool, notify=fetchingChanged)
    def isFetching(self) -> bool:
        return self._is_fetching

    @pyqtProperty(float, notify=progressChanged)
    def fetchProgress(self) -> float:
        return (self._fetch_completed / self._fetch_total) if self._fetch_total else 0.0

    @pyqtProperty(int, notify=progressChanged)
    def fetchCompleted(self) -> int:
        return self._fetch_completed

    @pyqtProperty(int, notify=progressChanged)
    def fetchTotal(self) -> int:
        return self._fetch_total

    @pyqtProperty(str, notify=activityChanged)
    def fetchActivity(self) -> str:
        """What the running fetch is doing: the back-off it waits out, else the lookup it is at."""
        return self._fetch_notice or self._fetch_activity

    @pyqtProperty(bool, notify=activityChanged)
    def fetchWaiting(self) -> bool:
        """True while the fetch waits out a back-off that the npm registry asked for."""
        return bool(self._fetch_notice)

    @pyqtProperty(str, notify=statusChanged)
    def statusMessage(self) -> str:
        return self._status

    @pyqtProperty(str, notify=countChanged)
    def countSummary(self) -> str:
        return self._count_summary

    @pyqtProperty(int, notify=selectionChanged)
    def selectedCount(self) -> int:
        return self._selected_count

    @pyqtProperty(int, notify=selectionChanged)
    def selectableCount(self) -> int:
        return self._selectable_count

    @pyqtProperty(bool, notify=selectionChanged)
    def headerChecked(self) -> bool:
        return self._header_checked

    @pyqtProperty("QVariantMap", notify=longestVersionsChanged)
    def longestVersions(self) -> dict:
        """Longest version per update column; the table keeps each column wide enough for it."""
        return self._longest_versions

    # ── recents ────────────────────────────────────────────────────────────────

    @pyqtProperty(bool, notify=recentsChanged)
    def hasRecents(self) -> bool:
        return bool(self._settings.recent_files)

    @pyqtProperty(int, notify=recentsChanged)
    def recentCount(self) -> int:
        return self._recent_model.count()

    @pyqtProperty(QUrl, notify=projectChanged)
    def initialFileDir(self) -> QUrl:
        base = (
            os.path.dirname(self._settings.last_opened_path)
            if self._settings.last_opened_path
            else os.path.expanduser("~")
        )
        return QUrl.fromLocalFile(base)

    @pyqtProperty(QUrl, notify=projectChanged)
    def initialFolderDir(self) -> QUrl:
        base = (
            os.path.dirname(os.path.dirname(self._settings.last_opened_path))
            if self._settings.last_opened_path
            else os.path.expanduser("~")
        )
        return QUrl.fromLocalFile(base)

    # ── open / close ─────────────────────────────────────────────────────────────

    @pyqtSlot(str)
    def openFile(self, path: str) -> None:
        try:
            original_data, deps = load_package(path)
        except Exception as exc:  # noqa: BLE001
            self.openError.emit("Error", f"Could not read package.json:\n{exc}")
            return

        self._file_path = path
        self._original_data = original_data
        self._deps = deps
        self._by_rowkey = {d.row_key: d for d in deps}

        self._settings.last_opened_path = path
        self._settings.add_recent(path)
        self._settings.save()
        self._refresh_recents()

        self._pending_install_names = set(self._settings.pending_installs.get(path, []))
        if self._pending_install_names and self._install_ran_externally(path):
            self._pending_install_names.clear()
            self._settings.pending_installs.pop(path, None)
            self._settings.save()
        for dep in self._deps:
            if dep.name in self._pending_install_names:
                dep.needs_install = True

        self._model.set_deps(self._deps)
        self.projectChanged.emit()
        self.hasFileChanged.emit()
        self._recompute_counts()
        self.startFetch()

    @pyqtSlot(QUrl)
    def openFileUrl(self, url: QUrl) -> None:
        path = url.toLocalFile()
        if path:
            self.openFile(path)

    @pyqtSlot(QUrl)
    def openFolderUrl(self, url: QUrl) -> None:
        folder = url.toLocalFile()
        if not folder:
            return
        candidate = os.path.join(folder, "package.json")
        if os.path.isfile(candidate):
            self.openFile(candidate)
        else:
            self.openError.emit("No package.json found", f"No package.json was found in:\n{folder}")

    @pyqtSlot()
    def closeFile(self) -> None:
        self._cancel_fetch()
        self._file_path = ""
        self._original_data = {}
        self._deps = []
        self._by_rowkey = {}
        self._model.set_deps([])
        self._set_status("")
        self.projectChanged.emit()
        self.hasFileChanged.emit()
        self._recompute_counts()
        self._recompute_selection()

    # ── fetch ──────────────────────────────────────────────────────────────────

    @pyqtSlot()
    @pyqtSlot(bool)
    def startRefresh(self, hard: bool = False) -> None:
        self.startFetch(bypass_cache=hard, reload_file=True)

    def startFetch(self, bypass_cache: bool = False, reload_file: bool = False) -> None:
        self._cancel_fetch()
        if (reload_file or bypass_cache) and self._file_path:
            self._reload_deps()
        if not self._deps:
            self._set_status("")  # nothing to check: leave no cancelled check's progress behind
            return

        for dep in self._deps:
            dep.fetch_status = "loading"
            dep.latest_patch = dep.latest_minor = dep.latest_major = None
            dep.patch_age = dep.minor_age = dep.major_age = None
            self._model.update_dep(dep)

        self._fetch_completed = 0
        self._fetch_total = len(self._deps)
        self._stop_reason = ""
        self.progressChanged.emit()
        self._set_activity("Starting…")
        self._set_fetching(True)
        self._set_status(f"Fetching updates for {len(self._deps)} packages…")

        worker = FetchWorker(
            self._deps,
            self._settings.min_age_days,
            cache=self._cache,
            cache_ttl_hours=self._settings.cache_ttl_hours,
            bypass_cache=bypass_cache,
        )
        thread = QThread()
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        # Handled only while this is the current check (see _from_run), so a
        # cancelled check can't end or alter the one that replaced it.
        self._check += 1
        for signal, handler in (
            (worker.package_ready, self._on_package_ready),
            (worker.progress, self._on_progress),
            (worker.error, self._on_fetch_error),
            (worker.activity, self._on_fetch_activity),
            (worker.notice, self._on_fetch_notice),
            (worker.stopped, self._on_fetch_stopped),
            (thread.finished, self._on_fetch_finished),
        ):
            signal.connect(partial(self._from_run, self._check, handler))
        self._worker, self._thread = worker, thread
        thread.start()

    def _reload_deps(self) -> None:
        try:
            original_data, new_deps = load_package(self._file_path)
        except Exception:
            return
        existing = {dep.row_key: dep for dep in self._deps}
        merged = []
        for new_dep in new_deps:
            old = existing.get(new_dep.row_key)
            if old is not None:
                old.raw_constraint = new_dep.raw_constraint
                old.current_version = new_dep.current_version
                merged.append(old)
            else:
                merged.append(new_dep)
        self._original_data = original_data
        self._deps = merged
        self._by_rowkey = {d.row_key: d for d in merged}
        self._model.set_deps(merged)
        self._recompute_counts()

    def _on_package_ready(self, row_key: tuple, updates: dict) -> None:
        dep = self._by_rowkey.get(row_key)
        if dep is None:
            return
        dep.fetch_status = "done"
        dep.latest_patch = updates.get("latest_patch")
        dep.latest_minor = updates.get("latest_minor")
        dep.latest_major = updates.get("latest_major")
        dep.patch_age = updates.get("patch_age")
        dep.minor_age = updates.get("minor_age")
        dep.major_age = updates.get("major_age")
        dep.current_age = updates.get("current_age")
        dep.repo_url = updates.get("repo_url")
        self._model.update_dep(dep)
        self._recompute_counts()

    def _on_progress(self, completed: int, total: int) -> None:
        self._fetch_completed = completed
        self._fetch_total = total
        self.progressChanged.emit()
        self._set_activity(self._fetch_activity)  # a back-off it waited out is over
        self._set_status(f"Fetching updates… {completed}/{total} packages checked")

    def _on_fetch_activity(self, message: str) -> None:
        self._set_activity(message)

    def _on_fetch_notice(self, message: str) -> None:
        """A back-off the registry asked for: say so above the progress bar and in the status bar."""
        self._set_activity(self._fetch_activity, notice=message)
        self._set_status(message)

    def _on_fetch_error(self, name: str, message: str) -> None:
        for dep in self._deps:
            if dep.name == name:
                dep.fetch_status = "error"
                dep.error_message = message
                self._model.update_dep(dep)

    def _on_fetch_stopped(self, reason: str) -> None:
        self._stop_reason = reason

    def _on_fetch_finished(self) -> None:
        self._worker = None  # both delete themselves (deleteLater)
        self._thread = None
        self._set_fetching(False)
        self._set_activity("")
        self._recompute_selection()
        self._recompute_counts()

        if self._file_path:
            self._settings.update_last_checked(self._file_path)
            self._refresh_recents()

        if self._stop_reason:
            checked = sum(1 for d in self._deps if d.fetch_status == "done")
            self._set_status(f"Stopped after {checked} of {len(self._deps)} packages: {self._stop_reason}")
            return

        has_updates = any(d.has_any_update for d in self._deps)
        errors = sum(1 for d in self._deps if d.fetch_status == "error")
        parts = [f"Done — {len(self._deps)} packages checked."]
        if has_updates:
            n = sum(1 for d in self._deps if d.has_any_update)
            parts.append(f"{n} have available updates.")
        else:
            parts.append("All packages are up-to-date.")
        if errors:
            parts.append(f"{errors} fetch error(s).")
        self._set_status("  ".join(parts))

    def _cancel_fetch(self) -> None:
        if self._worker:
            self._worker.cancel()
        if self._thread:
            try:
                if self._thread.isRunning():
                    self._thread.quit()
                    self._thread.wait(2000)
                    if self._thread.isRunning():
                        t = self._thread
                        self._zombie_threads.append(t)
                        t.finished.connect(
                            lambda: self._zombie_threads.remove(t) if t in self._zombie_threads else None
                        )
            except RuntimeError:
                pass
        self._worker = None
        self._thread = None
        # A new number drops what the cancelled check still sends (see
        # _from_run), so its end is shown here rather than when its thread
        # winds down.
        self._check += 1
        self._set_fetching(False)
        self._set_activity("")

    def _from_run(self, check: int, handler: Callable[..., None], *args) -> None:
        """
        Pass a signal of check number *check* on to *handler*, unless that
        check was cancelled since (the file was closed, or a new check
        started): what it had queued still arrives, and is dropped here.

        Told apart by number, not with sender(), which returns None once a
        cancelled check's objects are deleted, nor by holding the worker
        here: the connection would then keep it in a reference cycle, which
        the garbage collector may clear while a signal is still queued for
        it, and PyQt can crash delivering that signal.
        """
        if check == self._check:
            handler(*args)

    # ── single-row update ────────────────────────────────────────────────────

    @pyqtSlot(str, str)
    def updateSingle(self, rid: str, version: str) -> None:
        dep = self._model.dep_by_id(rid)
        if dep is None or not self._file_path:
            return
        try:
            save_package(self._file_path, self._original_data, [(dep, version)])
        except Exception as exc:  # noqa: BLE001
            self.openError.emit("Error", f"Failed to write package.json:\n{exc}")
            return
        try:
            new_data, _ = load_package(self._file_path)
            self._original_data = new_data
        except Exception:
            pass

        self._cache.invalidate(dep.name, dep.current_version)
        dep.raw_constraint = apply_prefix(dep.raw_constraint, version)
        dep.current_version = version
        dep.needs_install = True
        self._pending_install_names.add(dep.name)
        self._save_pending()

        if dep.latest_major == version:
            dep.latest_patch = dep.latest_minor = dep.latest_major = None
            dep.patch_age = dep.minor_age = dep.major_age = None
        elif dep.latest_minor == version:
            dep.latest_patch = dep.latest_minor = None
            dep.patch_age = dep.minor_age = None
        elif dep.latest_patch == version:
            dep.latest_patch = None
            dep.patch_age = None

        self._model.update_dep(dep)
        self._recompute_counts()
        self._recompute_selection()
        self._settings.update_last_checked(self._file_path)
        self._refresh_recents()
        self._set_status(f"✓  {dep.name} updated to {version} — run {self._install_hint()} to apply.")

    # ── bulk updates ────────────────────────────────────────────────────────────

    @staticmethod
    def _best(dep: DependencyInfo, mode: str) -> str | None:
        if mode == "patch":
            return dep.latest_patch
        if mode == "patch_minor":
            return dep.latest_minor or dep.latest_patch
        return dep.latest_major or dep.latest_minor or dep.latest_patch

    @pyqtSlot(str)
    def updateSelected(self, mode: str) -> None:
        updates = [(d, t) for d in self._model.selected_deps() if (t := self._best(d, mode))]
        if not updates:
            self.infoMessage.emit(
                "Nothing to update", "The selected packages have no available updates for the chosen mode."
            )
            return
        self._write_updates(updates)

    @pyqtSlot(str)
    def requestUpdateAll(self, mode: str) -> None:
        updates = [(d, t) for d in self._deps if (t := self._best(d, mode))]
        if not updates:
            self.infoMessage.emit("Nothing to update", "No packages have available updates matching the selected mode.")
            return
        label = {"patch": "Patch only", "patch_minor": "Patch & Minor only"}.get(mode, "All (including Major)")
        self.confirmUpdateAll.emit(len(updates), label, mode)

    @pyqtSlot(str)
    def applyUpdateAll(self, mode: str) -> None:
        updates = [(d, t) for d in self._deps if (t := self._best(d, mode))]
        if updates:
            self._write_updates(updates)

    def _write_updates(self, updates: list[tuple[DependencyInfo, str]]) -> None:
        if not self._file_path:
            return
        try:
            save_package(self._file_path, self._original_data, updates)
        except Exception as exc:  # noqa: BLE001
            self.openError.emit("Error", f"Failed to write package.json:\n{exc}")
            return
        for dep, new_version in updates:
            self._cache.invalidate(dep.name, dep.current_version)
            dep.raw_constraint = apply_prefix(dep.raw_constraint, new_version)
            dep.current_version = new_version
            self._pending_install_names.add(dep.name)
        self._save_pending()
        self.infoMessage.emit(
            "Updated",
            f"{len(updates)} package(s) updated in package.json.\n\nRun '{self._install_hint()}' to apply the changes.",
        )
        self.openFile(self._file_path)

    @pyqtSlot()
    def clearPending(self) -> None:
        self._pending_install_names.clear()
        self._save_pending()
        for dep in self._deps:
            if dep.needs_install:
                dep.needs_install = False
                self._model.update_dep(dep)
        self._recompute_selection()

    # ── filters ───────────────────────────────────────────────────────────────

    @pyqtSlot("QVariant")
    def setFilterGroup(self, group) -> None:
        self._proxy.set_group(group if group else None)
        self._recompute_selection()

    @pyqtSlot(bool)
    def setHideUptodate(self, hide: bool) -> None:
        self._proxy.set_hide_uptodate(hide)
        self._settings.hide_uptodate = hide
        self._settings.save()
        self._recompute_selection()

    @pyqtSlot(bool)
    def setOldOnly(self, old_only: bool) -> None:
        self._proxy.set_old_only(old_only)
        self._recompute_selection()

    @pyqtProperty(bool, constant=True)
    def hideUptodateInitial(self) -> bool:
        return self._settings.hide_uptodate

    # ── selection ───────────────────────────────────────────────────────────────

    @pyqtSlot(str, bool)
    def setSelected(self, rid: str, checked: bool) -> None:
        self._model.set_selected(rid, checked)
        self._recompute_selection()

    @pyqtSlot(bool)
    def toggleSelectAll(self, checked: bool) -> None:
        for proxy_row in range(self._proxy.rowCount()):
            src = self._proxy.mapToSource(self._proxy.index(proxy_row, 0)).row()
            dep = self._model.dep_at(src)
            if dep is None:
                continue
            selectable = dep.has_any_update or dep.needs_install or dep.fetch_status != "done"
            if selectable:
                self._model.set_selected(row_id(dep), checked)
        self._recompute_selection()

    # ── recents management ───────────────────────────────────────────────────────

    @pyqtSlot(str)
    def removeRecent(self, path: str) -> None:
        self._settings.recent_files = [r for r in self._settings.recent_files if r.get("path") != path]
        self._settings.save()
        self._refresh_recents()

    @pyqtSlot()
    def clearRecents(self) -> None:
        self._settings.recent_files = []
        self._settings.save()
        self._refresh_recents()

    # ── settings coordination ──────────────────────────────────────────────────

    @pyqtSlot()
    def applyDisplaySettings(self) -> None:
        """Re-read display-affecting settings (old-version threshold) into the proxy."""
        self._proxy.set_old_threshold(self._settings.old_version_threshold_days)
        self._recompute_selection()

    @pyqtSlot()
    def refetchForSettings(self) -> None:
        """Re-fetch (bypassing cache) after a setting that invalidates cached data."""
        if self._file_path:
            self.startFetch(bypass_cache=True)

    @pyqtSlot()
    def reopen(self) -> None:
        """Re-read the current package.json from disk and re-fetch (e.g. after git pull)."""
        if self._file_path:
            self.openFile(self._file_path)

    # ── lifecycle ─────────────────────────────────────────────────────────────

    @pyqtSlot()
    def shutdown(self) -> None:
        self._cancel_fetch()

    # ── internal ─────────────────────────────────────────────────────────────────

    def _refresh_recents(self) -> None:
        self._recent_model.set_entries(self._settings.recent_files)
        self.recentsChanged.emit()

    def _set_fetching(self, value: bool) -> None:
        if self._is_fetching != value:
            self._is_fetching = value
            self.fetchingChanged.emit()

    def _set_status(self, message: str) -> None:
        if self._status != message:
            self._status = message
            self.statusChanged.emit()

    def _set_activity(self, activity: str, notice: str = "") -> None:
        if (activity, notice) != (self._fetch_activity, self._fetch_notice):
            self._fetch_activity, self._fetch_notice = activity, notice
            self.activityChanged.emit()

    def _recompute_counts(self) -> None:
        total = len(self._deps)
        done = sum(1 for d in self._deps if d.fetch_status == "done")
        have = sum(1 for d in self._deps if d.has_any_update)
        summary = f"{total} packages  ·  {done} checked  ·  {have} with updates" if total else ""
        if summary != self._count_summary:
            self._count_summary = summary
            self.countChanged.emit()

    def _recompute_selection(self) -> None:
        selected_ids = {row_id(d) for d in self._model.selected_deps()}
        selectable = 0
        selected = 0
        for proxy_row in range(self._proxy.rowCount()):
            src = self._proxy.mapToSource(self._proxy.index(proxy_row, 0)).row()
            dep = self._model.dep_at(src)
            if dep is None:
                continue
            can = not self._is_fetching and (dep.has_any_update or dep.needs_install or dep.fetch_status != "done")
            if can:
                selectable += 1
                if row_id(dep) in selected_ids:
                    selected += 1
        header = selectable > 0 and selected == selectable
        if (selectable, selected, header) != (self._selectable_count, self._selected_count, self._header_checked):
            self._selectable_count = selectable
            self._selected_count = selected
            self._header_checked = header
            self.selectionChanged.emit()

    def _recompute_longest_versions(self) -> None:
        longest = self._model.longest_versions()
        # While the open project's versions are being (re)fetched they only grow, so a
        # refresh doesn't shrink the columns to "Loading…" and widen them again.
        if self._longest_versions_path == self._file_path and any(
            d.fetch_status in ("loading", "pending") for d in self._deps
        ):
            longest = {k: max(v, self._longest_versions[k], key=len) for k, v in longest.items()}
        self._longest_versions_path = self._file_path
        if longest != self._longest_versions:
            self._longest_versions = longest
            self.longestVersionsChanged.emit()

    def _save_pending(self) -> None:
        if not self._file_path:
            return
        if self._pending_install_names:
            self._settings.pending_installs[self._file_path] = list(self._pending_install_names)
        else:
            self._settings.pending_installs.pop(self._file_path, None)
        self._settings.save()

    @staticmethod
    def _install_ran_externally(path: str) -> bool:
        pkg_mtime = os.path.getmtime(path)
        directory = os.path.dirname(path)
        lock_files = [lf for pm in PackageManager for lf in pm.lockfiles]
        return any(
            os.path.getmtime(os.path.join(directory, lf)) >= pkg_mtime
            for lf in lock_files
            if os.path.exists(os.path.join(directory, lf))
        )

    @pyqtSlot(str)
    def setActivePackageManager(self, manager_id: str) -> None:
        """Keep _active_pm in sync with PackageManagerController (wired in main.py)."""
        pm = PackageManager.from_id(manager_id)
        if pm is not None:
            self._active_pm = pm

    def _install_hint(self) -> str:
        """The install command for the current project's manager, e.g. 'pnpm install'."""
        return " ".join(self._active_pm.install_cmd())
