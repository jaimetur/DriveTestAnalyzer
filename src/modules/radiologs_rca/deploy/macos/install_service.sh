#!/bin/sh
# Installs the launchd agent "com.logsrca.watch" that keeps the watch running while the user is logged in.
# Run as the user who will own it: sh deploy/macos/install_service.sh
set -e
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
PLIST="$HOME/Library/LaunchAgents/com.logsrca.watch.plist"
if [ -x "$ROOT/RadioLogsRCA" ]; then ARGS="<string>$ROOT/RadioLogsRCA</string><string>run</string><string>--watch</string>"
else ARGS="<string>$ROOT/.venv/bin/python</string><string>$ROOT/radiologs_rca_runner/radiologs_rca_run.py</string><string>--watch</string>"; fi
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.logsrca.watch</string>
  <key>ProgramArguments</key><array>$ARGS</array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$ROOT/data/work/logs/launchd.log</string>
  <key>StandardErrorPath</key><string>$ROOT/data/work/logs/launchd.log</string>
</dict></plist>
PL
mkdir -p "$ROOT/data/work/logs"
launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"
echo "Agent com.logsrca.watch installed and started."
