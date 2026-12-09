#!/bin/sh
# Installs the systemd service "radiologs-rca" that keeps the watch running (schedule from radiologs_rca_settings.json).
# Run with sudo from anywhere: sudo sh deploy/linux/install_service.sh [user]
set -e
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
RUN_AS=${1:-${SUDO_USER:-root}}
if [ -x "$ROOT/RadioLogsRCA" ]; then EXEC="$ROOT/RadioLogsRCA run --watch"; else EXEC="$ROOT/.venv/bin/python $ROOT/radiologs_rca_runner/radiologs_rca_run.py --watch"; fi
cat > /etc/systemd/system/radiologs-rca.service <<UNIT
[Unit]
Description=RadioLogs RCA watch (download, process and publish drive test logs)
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
systemctl enable --now radiologs-rca
echo "Service radiologs-rca installed and started (journalctl -u radiologs-rca -f to follow it)."
