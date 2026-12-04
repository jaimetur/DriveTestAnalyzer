#!/bin/sh
# Installs the systemd service "logs-rca" that keeps the watch running (schedule from logs_rca_settings.json).
# Run with sudo from anywhere: sudo sh deploy/linux/install_service.sh [user]
set -e
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
RUN_AS=${1:-${SUDO_USER:-root}}
if [ -x "$ROOT/LogsRCA" ]; then EXEC="$ROOT/LogsRCA run --watch"; else EXEC="$ROOT/.venv/bin/python $ROOT/logs_rca_runner/logs_rca_run.py --watch"; fi
cat > /etc/systemd/system/logs-rca.service <<UNIT
[Unit]
Description=Logs RCA watch (download, process and publish drive test logs)
After=network-online.target

[Service]
User=$RUN_AS
WorkingDirectory=$ROOT
ExecStart=$EXEC
Restart=always
RestartSec=60

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now logs-rca
echo "Service logs-rca installed and started (journalctl -u logs-rca -f to follow it)."
