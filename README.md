> **This project was fully generated with [Claude Code](https://claude.ai/code).**

# Package.json Updater

A desktop app for keeping your JavaScript dependencies up to date. It works with **npm, Yarn, pnpm, and Bun**. Open a `package.json`, see available patch / minor / major upgrades fetched live from the npm registry, and apply them in one click — without touching the terminal.

![Screenshot](app_image.png)

---

## Features

- **Three-column update view** — Patch, Minor, and Major upgrades shown side by side with the release age of each version
- **Constraint-type badge** — each row shows the version constraint type (Compatible `^`, Tilde `~`, Exact, Range, Wildcard, Local, Any)
- **Per-dependency update button** — click ↑ on any version to write that single change to disk immediately, no re-fetch required
- **Bulk updates** — select multiple packages with checkboxes (including a header _Select All_) and hit _Update Selected_, or use _Update All_ with a configurable scope (Patch only, Patch & Minor only, or all levels including Major)
- **Package-manager aware** — detects npm / Yarn / pnpm / Bun from the project's lockfile, asks when several lockfiles are present, and lets you choose a manager per folder; every command-line action uses the right tool
- **Install** — run your project's install command (`npm install`, `yarn install`, `pnpm install`, or `bun install`) in the project directory from the toolbar; an in-app overlay streams the live output and reports success or failure
- **npm result cache** — fetched registry data is cached to disk with a configurable TTL so subsequent opens are instant; cache age is shown in the status bar
- **Hard refresh** — bypass the cache entirely and re-fetch all package data fresh from the registry
- **Version age filter** — hide versions published less than N days ago to avoid recently-yanked releases
- **Old version warning** — a ⚠ badge on the installed version when it has not been updated for longer than a configurable threshold (months or years); filter bar lets you show only flagged packages
- **Group filtering** — show only `dependencies`, `devDependencies`, or `overrides`
- **Hide up-to-date** — collapse rows that have no available upgrade
- **Merge Patch and Minor** — optional display setting that combines the Patch and Minor columns into one
- **Resizable columns** — drag the dividers in the table header to resize columns; widths are remembered between sessions, and the Patch, Minor and Major columns never get narrower than their longest version and its ↑ button
- **Git integration** — current branch shown in the filter bar; a pull button appears when the working copy is behind the remote
- **Recent files** — start screen remembers the last opened projects with last-checked timestamps; scrollable when the list grows long
- **Light & dark theme** — toggle in the toolbar, persisted between sessions
- **Update check** — Settings → About says when a newer release is out on GitHub and links to its downloads

---

## Usage

1. Click **Open Folder** or **Open package.json** on the start screen (or use `⌘O` / `Ctrl+O`)
2. The app fetches the latest versions for every dependency from the npm registry
3. Upgrades appear colour-coded by bump level — **blue** patch, **green** minor, **amber** major
4. Click the **↑** button in any cell to apply that single upgrade immediately
5. Or tick the checkboxes and click **Update Selected** / **Update All**
6. Click **📦 install** in the toolbar to install the written changes without leaving the app

### Settings

Open **⚙ Settings** in the toolbar to configure:

| Panel                   | Options                                                                             |
|-------------------------|-------------------------------------------------------------------------------------|
| **Theme**               | Light or dark                                                                       |
| **Version Age Filter**  | Only show versions published at least N days ago (default: 0 — no filter)           |
| **Old Version Warning** | Show ⚠ on packages not updated in N months/years (default: 12 months; 0 = disabled) |
| **Version Cache**       | Cache TTL (default: 24 h; 0 = always fetch live) and _Clear Cache Now_              |
| **Display**             | Merge Patch and Minor columns into one                                              |
| **Package Managers**    | Default package manager, and per-folder overrides you can remove                    |
| **About**               | App version, whether a newer release is out, and a link to the releases             |

---

## Package managers

The app supports **npm, Yarn, pnpm, and Bun**. All four read and write the same
`package.json` and resolve versions from the npm registry, so only the
command-line operations differ. The active manager is resolved per project, in
this order:

1. A per-folder override you've pinned (via the 📦 toolbar badge or Settings)
2. The `packageManager` field in `package.json` (Corepack)
3. The lockfile in the project or the nearest parent for monorepos:
   `package-lock.json` / `npm-shrinkwrap.json` → npm, `yarn.lock` → Yarn,
   `pnpm-lock.yaml` → pnpm, `bun.lock` / `bun.lockb` → Bun
4. If several lockfiles are found, the app asks which manager to use
5. Otherwise, the global default (npm, unless changed in Settings)

The current manager is shown in the toolbar badge and status bar. Click the
badge to change it. Per-folder pins and the global default are managed under
**Settings → Package Managers**.

---

## Network use

Version checks only talk to the npm registry, `registry.npmjs.org`: one
request per package for its metadata, and none for results still in the cache.
While a check runs, the line above the progress bar names the package being
looked up, next to a count of how many are done.

Requests reuse one connection, name the app in their User-Agent, and start at
least 0.2 s apart. When the registry answers 429 Too Many Requests (or 503),
the app waits as long as it asks and tries again; meanwhile the progress bar
turns amber and says when it will retry. If it keeps refusing, the
check stops: cached results are still shown, the remaining rows say they
weren't checked, and the status bar says when to try again.

Settings → About also asks GitHub's API (`api.github.com`) for the app's
newest release: once a session, when you first open it, and on a later visit
only if that check failed. Without a token GitHub allows 60 requests an hour
per IP address; if the check fails, the page still links to the releases.

---

## Data storage

The app stores two files on disk. Both are created automatically on first run.

| File | Windows | macOS | Linux |
| --- | --- | --- | --- |
| **Settings** (`settings.ini`) | `%APPDATA%\PackageJsonUpdater\` | `~/.config/PackageJsonUpdater/` | `$XDG_CONFIG_HOME/PackageJsonUpdater/` (default `~/.config/PackageJsonUpdater/`) |
| **npm cache** (`npm_cache.json`) | `%APPDATA%\PackageJsonUpdater\` | `~/Library/Caches/package-json-updater/` | `$XDG_CACHE_HOME/package-json-updater/` (default `~/.cache/package-json-updater/`) |

---

## Requirements

- [uv](https://docs.astral.sh/uv/), which installs Python 3.14 (the exact version is in `.python-version`, which the release builds use too) and the packages below
- PyQt6 — the UI is built with **Qt Quick (QML)**; PyQt6 bundles the required Qt Quick / Controls modules
- requests
- packaging

`pyproject.toml` pins each of these to an exact version, and `uv.lock` pins the
packages they depend on as well.

At runtime, Node.js and whichever package manager your projects use must be
installed and on your `PATH` (npm ships with Node; enable Yarn/pnpm with
`corepack enable`, or install Bun separately). The app also searches common
install locations when resolving them: 
Homebrew, Volta, nvm, fnm, asdf, `~/.bun/bin`, and the pnpm home directory.

---

## Installation

```bash
# 1. Install uv (macOS: brew install uv; other systems:
#    https://docs.astral.sh/uv/getting-started/installation/)

# 2. Clone the repository
git clone <repo-url>
cd package-json-updater

# 3. Install Python 3.14, the dependencies and the `app` command into .venv
uv sync
```

---

## Running

```bash
uv run app
```

`app` is defined under `[project.scripts]` in `pyproject.toml` and runs `main()` in
`main.py`, so `uv run python main.py` does the same. With the environment activated
(`source .venv/bin/activate`, Windows: `.venv\Scripts\activate`), `app` alone works.

---

## Linting and formatting

The code is checked and formatted with [Ruff](https://docs.astral.sh/ruff/); its settings are in
`pyproject.toml`. Ruff is only needed for development, so it is in the `dev` dependency group,
which `uv sync` installs and the release build leaves out:

```bash
uv run ruff check .          # report problems
uv run ruff check . --fix    # fix what can be fixed automatically
uv run ruff format .         # format the code
```

In VS Code, install the Ruff extension (`charliermarsh.ruff`) and select it as the Python formatter.

---

## Updating dependencies

All versions are fixed. `pyproject.toml` pins each dependency to an exact version
(`==`), and `uv.lock` pins every package, including the packages those depend on,
with hashes. `uv sync`, the build scripts and the release workflow install exactly
what `uv.lock` says, so every install and release build gets the tested versions,
and nothing changes until you change it. To update:

```bash
# 1. See which dependencies have a newer version
uv tree --outdated --all-groups --depth 1

# 2. Raise their versions (after ==) in pyproject.toml, then update uv.lock and install
uv lock
uv sync

# 3. Run Ruff and the tests, then start the app and click through it (the tests don't cover the QML)
uv run ruff check . && uv run ruff format --check .
uv run python -m unittest discover -s tests -t .
uv run app

# 4. Commit pyproject.toml and uv.lock
```

`uv lock` changes only the versions you raised, and any package that has to move
with them. The packages that are not in `pyproject.toml`, such as certifi, urllib3
and PyQt6-Qt6, stay where they are until you run `uv lock --upgrade`, which moves
them all to the newest versions the pins allow (`uv lock --upgrade-package certifi`
moves one); then continue with `uv sync` and step 3.

For a newer Python, change `.python-version`: the release workflow reads the same
file, so pick a version that
[actions/python-versions](https://github.com/actions/python-versions/releases) has
for Linux, macOS and Windows. `.github/workflows/release.yml` also pins uv itself
(`version:` under `astral-sh/setup-uv`), the version of each action it uses and the
runner images (`ubuntu-26.04`, `macos-26`, `windows-2025`); raise those by hand as
well. GitHub retires runner images after a few years, and the workflow stops until
you raise them.

---

## Project structure

The UI is **Qt Quick (QML)**; Python `QObject` controllers expose the
application logic to QML as context properties (`App`, `Project`, `Install`,
`Pm`, `Git`). The `core`, `models`, and `workers` layers are pure logic with no
UI coupling.

```
package-json-updater/
├── main.py                     # Entry point — boots the QML engine
├── _version.py                 # Version string
├── assets/                     # SVG / PNG icons
├── qml/                        # Qt Quick (QML) user interface
│   ├── Main.qml                # App window: toolbar, page stack, status bar
│   ├── screens/                # Top-level pages
│   │   ├── StartScreen.qml     #   start screen with recent files
│   │   ├── ProjectView.qml     #   filter bar + dependency table + action bar
│   │   └── SettingsPage.qml    #   theme, filters, cache, display, about
│   ├── components/             # Feature-specific widgets
│   │   ├── DependencyTable.qml #   table header + ListView
│   │   ├── DependencyRow.qml   #   per-dependency row delegate
│   │   ├── VersionCell.qml     #   Patch / Minor / Major cell + ↑ button
│   │   ├── ActionBar.qml, RecentFileRow.qml, HeaderLabel.qml
│   │   ├── ThemeCard.qml, MiniPreview.qml   # settings theme previews
│   │   ├── InstallOverlay.qml               # live install output overlay
│   │   └── PackageManagerDialog.qml         # package-manager picker dialog
│   ├── controls/               # Generic reusable widgets
│   │   ├── AppButton.qml, AppCheckBox.qml, AppComboBox.qml, AppSpinBox.qml
│   │   ├── AppToolButton.qml, AppToolTip.qml, AppMenu.qml, AppMenuItem.qml
│   │   ├── Badge.qml, LinkButton.qml, SplitButton.qml, ThinScrollBar.qml
│   │   └── FlashMessage.qml, ModalDialog.qml
│   └── App/                    # Theme module (import App)
│       ├── qmldir
│       └── Theme.qml           #   singleton light / dark colour palette
├── app/                        # QObject controllers + models bound to QML
│   ├── app_controller.py               # Theme, versions, settings, PM defaults → `App`
│   ├── project_controller.py           # Open/close, fetch, updates, filters    → `Project`
│   ├── dependency_model.py             # QAbstractListModel + filter proxy
│   ├── recent_files_model.py           # Recent-files list model
│   ├── install_controller.py           # Active PM's install via QProcess        → `Install`
│   ├── package_manager_controller.py   # Active PM + picker dialog               → `Pm`
│   └── git_controller.py               # Branch/behind, fetch/pull, .nvmrc       → `Git`
├── core/
│   ├── npm_registry.py         # npm registry API calls
│   ├── http_client.py          # Paced HTTP session with 429 / Retry-After back-off
│   ├── app_update.py           # Newest release on GitHub, for Settings → About
│   ├── npm_cache.py            # Disk-backed registry result cache
│   ├── node_env.py             # Resolves PATH for node + package managers
│   ├── package_json.py         # Read / write package.json
│   ├── package_manager.py      # PM detection + per-manager command builders
│   ├── semver_utils.py         # Version comparison helpers
│   └── git_info.py             # Local git branch / behind-count helpers
├── models/
│   ├── dependency.py           # DependencyInfo dataclass
│   └── settings.py             # Persistent app settings (incl. PM default + overrides)
├── workers/
│   └── fetch_worker.py         # QThread worker for npm registry fetches
├── tests/                      # unittest suite (pure logic + controllers)
│   ├── test_package_manager.py            # detection + command builders
│   ├── test_http_client.py                # request pacing + 429 back-off
│   ├── test_app_update.py                 # update check: GitHub's answer, once a session
│   ├── test_fetch_worker.py               # rate-limited fetch runs
│   ├── test_fetch_restart.py              # restart or close mid-check
│   ├── test_settings_package_manager.py   # settings persistence
│   ├── test_exec_wiring.py                # install/version wiring
│   ├── test_node_env.py                   # nvm aliases → node on PATH
│   ├── test_pm_controller.py              # picker + overrides
│   └── test_app_controller_pm.py          # settings-panel API
└── release/
    ├── build.sh / build.bat    # Platform-specific PyInstaller build scripts
    └── package_json_updater.spec  # PyInstaller spec
```
