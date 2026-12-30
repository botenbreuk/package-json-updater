@echo off
setlocal

set SCRIPT_DIR=%~dp0
set PROJECT_ROOT=%SCRIPT_DIR%..

echo === Package.json Updater Build ===
echo Project root: %PROJECT_ROOT%

echo.
echo --- Installing build dependencies ---
rem The versions in uv.lock, plus PyInstaller from the build group; not the app
rem itself, which PyInstaller freezes from source. That takes the `app` command
rem out of .venv; the next `uv run app` puts it back.
uv sync --project "%PROJECT_ROOT%" --locked --group build --no-install-project
if errorlevel 1 goto :error

if not exist "%SCRIPT_DIR%icons\icon.ico" (
    echo.
    echo --- Converting icons ---
    rem In a throwaway environment that has only Pillow, at its version in uv.lock
    uv run --project "%PROJECT_ROOT%" --locked --isolated --only-group icons python "%SCRIPT_DIR%convert_icon.py"
    if errorlevel 1 goto :error
) else (
    echo.
    echo --- Icons already present, skipping conversion ---
)

echo.
echo --- Running PyInstaller ---
uv run --project "%PROJECT_ROOT%" --no-sync pyinstaller "%SCRIPT_DIR%package_json_updater.spec" ^
    --distpath "%PROJECT_ROOT%\dist" ^
    --workpath "%PROJECT_ROOT%\build" ^
    --noconfirm
if errorlevel 1 goto :error

echo.
echo === Build Complete ===
if exist "%PROJECT_ROOT%\dist\PackageJsonUpdater.exe" (
    echo Output: %PROJECT_ROOT%\dist\PackageJsonUpdater.exe
) else (
    echo Error: Expected output not found
    goto :error
)

goto :eof

:error
echo Build failed!
exit /b 1
