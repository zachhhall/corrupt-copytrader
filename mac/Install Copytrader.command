#!/bin/bash
# Installs the "Corrupt Copytrader" Mac app (the dashboard for your GitHub copy-trading bot).
# The bot itself runs on GitHub - this app only shows what it's doing and lets you control it.
set -e
SRC="$(cd "$(dirname "$0")" && pwd)/files"
DST="$HOME/CopyTrader"
APP="$HOME/Applications/Corrupt Copytrader.app"
echo "== Installing Corrupt Copytrader =="
mkdir -p "$DST" "$HOME/Applications"
cp "$SRC/copytrader_app.py" "$SRC/panel.html" "$DST/"
RUN=""; if [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = "1" ]; then RUN="arch -arm64"; fi

PY=""
if [ -x "$HOME/JARVIS-BTC/.venv/bin/python" ] && $RUN "$HOME/JARVIS-BTC/.venv/bin/python" -c "import webview" >/dev/null 2>&1; then
  PY="$HOME/JARVIS-BTC/.venv/bin/python"; echo "Using the Python setup from DLO."
else
  echo "Setting up Python for the app (about a minute)..."
  [ -x "$DST/.venv/bin/python" ] || $RUN python3 -m venv "$DST/.venv"
  $RUN "$DST/.venv/bin/python" -m pip install -q --disable-pip-version-check --upgrade pip
  $RUN "$DST/.venv/bin/python" -m pip install -q --disable-pip-version-check pywebview
  PY="$DST/.venv/bin/python"
fi
$RUN "$PY" -c "import webview" && echo "Window component: OK"
echo "$PY" > "$DST/python_path"

rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$SRC/AppIcon.icns" "$APP/Contents/Resources/"
cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Corrupt Copytrader</string>
  <key>CFBundleDisplayName</key><string>Corrupt Copytrader</string>
  <key>CFBundleIdentifier</key><string>com.zach.copytrader</string>
  <key>CFBundleVersion</key><string>1.0</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>launcher</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>LSArchitecturePriority</key><array><string>arm64</string><string>x86_64</string></array>
  <key>NSHighResolutionCapable</key><true/>
</dict></plist>
PLIST
cat > "$APP/Contents/MacOS/launcher" <<'LAUNCH'
#!/bin/bash
DIR="$HOME/CopyTrader"
PY="$(cat "$DIR/python_path" 2>/dev/null)"
RUN=""; if [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = "1" ]; then RUN="arch -arm64"; fi
cd "$DIR" || exit 1
echo "=== $(date) launch ===" >> "$DIR/app.log"
export PYTHONWARNINGS=ignore
$RUN "$PY" copytrader_app.py >> "$DIR/app.log" 2>&1
if [ $? -ne 0 ]; then osascript -e 'display alert "Corrupt Copytrader stopped with an error" message "Details are in ~/CopyTrader/app.log"'; fi
LAUNCH
chmod +x "$APP/Contents/MacOS/launcher"
xattr -cr "$APP" 2>/dev/null || true
touch "$APP"
echo
echo "Done. Opening Corrupt Copytrader... (find it later with Cmd+Space, type Copytrader)"
open "$APP"
echo
read -r -p "Press Return to close this window..."
