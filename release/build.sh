#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"

echo "=== Package.json Updater Build ==="
echo "Project root: $PROJECT_ROOT"

echo ""
echo "--- Installing build dependencies ---"
# The versions in uv.lock, plus PyInstaller from the build group; not the app
# itself, which PyInstaller freezes from source. That takes the `app` command
# out of .venv; the next `uv run app` puts it back.
uv sync --project "$PROJECT_ROOT" --locked --group build --no-install-project

if [ ! -f "$SCRIPT_DIR/icons/icon.icns" ]; then
    echo ""
    echo "--- Converting icons ---"
    # In a throwaway environment that has only Pillow, at its version in uv.lock
    uv run --project "$PROJECT_ROOT" --locked --isolated --only-group icons python "$SCRIPT_DIR/convert_icon.py"
else
    echo ""
    echo "--- Icons already present, skipping conversion ---"
fi

echo ""
echo "--- Running PyInstaller ---"
uv run --project "$PROJECT_ROOT" --no-sync pyinstaller "$SCRIPT_DIR/package_json_updater.spec" \
    --distpath "$PROJECT_ROOT/dist" \
    --workpath "$PROJECT_ROOT/build" \
    --noconfirm

echo ""
echo "=== Build Complete ==="
if [[ "$(uname)" == "Darwin" ]]; then
    OUTPUT="$PROJECT_ROOT/dist/PackageJsonUpdater.app"
    if [ -d "$OUTPUT" ]; then
        echo ""
        echo "--- Ad-hoc signing macOS app ---"
        codesign --force --deep --sign - "$OUTPUT"
        echo "Signed: $OUTPUT"

        SIZE=$(du -sh "$OUTPUT" | cut -f1)
        echo "Output: $OUTPUT ($SIZE)"
        echo "Run with: open $OUTPUT"
    else
        echo "Error: Expected output not found at $OUTPUT"
        exit 1
    fi
else
    OUTPUT="$PROJECT_ROOT/dist/PackageJsonUpdater"
    if [ -f "$OUTPUT" ]; then
        SIZE=$(du -h "$OUTPUT" | cut -f1)
        echo "Output: $OUTPUT ($SIZE)"
    else
        echo "Error: Expected output not found at $OUTPUT"
        exit 1
    fi
fi
