#!/usr/bin/env bash
# Ubuntu sunucuda tek komutla kurulum: bash kur.sh
set -e
cd "$(dirname "$0")"
sudo apt-get update -y && sudo apt-get install -y python3-venv git
python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
[ -f config.ini ] || cp config.ornek.ini config.ini
sudo tee /etc/systemd/system/crt-bot.service >/dev/null <<UNIT
[Unit]
Description=CRT v4 islem botu
After=network-online.target
[Service]
WorkingDirectory=$(pwd)
ExecStart=$(pwd)/.venv/bin/python $(pwd)/crt_bot.py
Restart=always
RestartSec=60
User=$(whoami)
[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo timedatectl set-ntp true || true
echo "Kurulum bitti. Şimdi: nano config.ini  (düzenle)  sonra: sudo systemctl enable --now crt-bot"
