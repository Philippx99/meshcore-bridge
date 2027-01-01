#!/bin/bash
# Richtet die Bridge auf Raspberry Pi OS ein (Autostart per systemd). Aufruf: bash install-pi.sh
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
sudo apt-get update
sudo apt-get install -y python3-venv bluez
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || { echo "Python 3.10+ nötig (Raspberry Pi OS Bookworm oder neuer)"; exit 1; }
python3 -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install -r "$DIR/requirements.txt"
sudo tee /etc/systemd/system/meshcore-bridge.service >/dev/null <<UNIT
[Unit]
Description=MeshCore Web-Bridge
Wants=network-online.target
After=network-online.target bluetooth.service

[Service]
User=$(id -un)
WorkingDirectory=$DIR
ExecStart="$DIR/.venv/bin/python" "$DIR/bridge.py"
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable meshcore-bridge
sudo systemctl restart meshcore-bridge
echo "Fertig: http://$(hostname -I | awk '{print $1}'):1811"
